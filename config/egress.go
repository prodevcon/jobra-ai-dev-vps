// Forward HTTP and CONNECT from the workspace. Only Tailscale addresses use
// tailscaled; never relay into the private Hub network with Serve's identity.
package main

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net"
	"net/http"
	"net/http/httputil"
	"net/netip"
	"strconv"
	"strings"
	"time"
)

var (
	tail4   = netip.MustParsePrefix("100.64.0.0/10")
	tail6   = netip.MustParsePrefix("fd7a:115c:a1e0::/48")
	public6 = netip.MustParsePrefix("2000::/3")
	denied  = errors.New("unavailable destination")
)

// route classifies an unmapped destination. An empty result denies the connection.
func route(ip netip.Addr) string {
	ip = ip.Unmap()
	switch {
	case !ip.IsValid() || ip.Zone() != "" || ip.String() == "100.100.100.100" || ip.String() == "fd7a:115c:a1e0::53":
		return ""
	case tail4.Contains(ip) || tail6.Contains(ip):
		return "tail"
	case ip.IsGlobalUnicast() && !ip.IsPrivate() && (ip.Is4() || public6.Contains(ip)):
		return "public"
	}
	return ""
}

// Resolve MagicDNS against this installation even on a host outside the tailnet.
// Only a fixed read-only status query can reach the private control socket.
var statusClient = &http.Client{
	Timeout: 3 * time.Second,
	Transport: &http.Transport{DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
		return (&net.Dialer{}).DialContext(ctx, "unix", "/tmp/tailscaled.sock")
	}},
	CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
}

// peerAddress matches a full peer DNS name and returns only a tailnet address.
func peerAddress(ctx context.Context, host string) (netip.Addr, error) {
	req, err := http.NewRequestWithContext(ctx, "GET", "http://local-tailscaled.sock/localapi/v0/status", nil)
	if err != nil {
		return netip.Addr{}, err
	}
	res, err := statusClient.Do(req)
	if err != nil {
		return netip.Addr{}, err
	}
	defer res.Body.Close()
	if res.StatusCode != 200 {
		return netip.Addr{}, denied
	}
	var status struct {
		Peer map[string]struct {
			DNSName      string
			TailscaleIPs []netip.Addr
		}
	}
	if json.NewDecoder(io.LimitReader(res.Body, 16<<20)).Decode(&status) != nil {
		return netip.Addr{}, denied
	}
	for _, p := range status.Peer {
		if strings.EqualFold(strings.TrimSuffix(p.DNSName, "."), host) {
			for _, ip := range p.TailscaleIPs {
				if route(ip) == "tail" {
					return ip, nil
				}
			}
		}
	}
	return netip.Addr{}, denied
}

// dial checks each resolved IP before opening a TCP connection to that exact address.
func dial(ctx context.Context, _, addr string) (net.Conn, error) {
	host, port, err := net.SplitHostPort(addr)
	if err != nil {
		return nil, denied
	}
	n, err := strconv.ParseUint(port, 10, 16)
	if err != nil || n == 0 {
		return nil, denied
	}
	ctx, cancel := context.WithTimeout(ctx, 12*time.Second)
	defer cancel()
	host = strings.TrimSuffix(strings.ToLower(host), ".")
	if strings.HasSuffix(host, ".ts.net") {
		if peer, err := peerAddress(ctx, host); err == nil {
			return tailDial(ctx, netip.AddrPortFrom(peer, uint16(n)).String())
		}
		// A public ts.net name can also be served by Funnel.
	}
	ips, err := net.DefaultResolver.LookupNetIP(ctx, "ip", host)
	if err != nil {
		return nil, denied
	}
	var d net.Dialer
	for _, ip := range ips {
		// Dial the exact address checked above, even if DNS changes.
		target := netip.AddrPortFrom(ip.Unmap(), uint16(n)).String()
		switch route(ip) {
		case "tail":
			return tailDial(ctx, target)
		case "public":
			if c, err := d.DialContext(ctx, "tcp", target); err == nil {
				return c, nil
			}
		}
	}
	return nil, denied
}

// tailDial opens a CONNECT tunnel through the loopback proxy to a checked tailnet address.
func tailDial(ctx context.Context, target string) (net.Conn, error) {
	var d net.Dialer
	c, err := d.DialContext(ctx, "tcp", "127.0.0.1:1056")
	if err != nil {
		return nil, err
	}
	deadline, _ := ctx.Deadline()
	c.SetDeadline(deadline)
	req := &http.Request{Method: http.MethodConnect, Host: target}
	if _, err = io.WriteString(c, "CONNECT "+target+" HTTP/1.1\r\nHost: "+target+"\r\n\r\n"); err == nil {
		r := bufio.NewReader(c)
		if res, err := http.ReadResponse(r, req); err == nil && res.StatusCode == 200 {
			c.SetDeadline(time.Time{})
			return &bufferedConn{c, r}, nil
		}
	}
	c.Close()
	return nil, denied
}

// bufferedConn preserves tunnel bytes read ahead while parsing the CONNECT response.
type bufferedConn struct {
	net.Conn
	r *bufio.Reader
}

func (c *bufferedConn) Read(b []byte) (int, error) { return c.r.Read(b) }

func main() {
	forward := &httputil.ReverseProxy{
		Rewrite:   func(r *httputil.ProxyRequest) { r.Out.Host = r.Out.URL.Host },
		Transport: &http.Transport{DialContext: dial, IdleConnTimeout: 60 * time.Second, ResponseHeaderTimeout: 60 * time.Second},
		ErrorLog:  log.New(io.Discard, "", 0),
	}
	handle := func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodConnect {
			if r.URL.Scheme != "http" || r.URL.Host == "" || !strings.EqualFold(r.URL.Host, r.Host) {
				http.Error(w, "absolute HTTP URL required", 400)
				return
			}
			forward.ServeHTTP(w, r)
			return
		}
		upstream, err := dial(r.Context(), "tcp", r.Host)
		if err != nil {
			http.Error(w, "unavailable", 502)
			return
		}
		defer upstream.Close()
		client, buf, err := w.(http.Hijacker).Hijack()
		if err != nil {
			return
		}
		defer client.Close()
		if _, err = io.WriteString(client, "HTTP/1.1 200 Connection Established\r\n\r\n"); err != nil {
			return
		}
		done := make(chan struct{}, 2)
		go func() { io.Copy(upstream, buf.Reader); done <- struct{}{} }()
		go func() { io.Copy(client, upstream); done <- struct{}{} }()
		<-done
	}
	// The alias exists on the egress network only, never on the Hub network.
	listener, err := net.Listen("tcp4", "workspace-egress:1055")
	if err != nil {
		log.Fatal(err)
	}
	server := http.Server{Handler: http.HandlerFunc(handle), ReadHeaderTimeout: 10 * time.Second, IdleTimeout: 90 * time.Second, MaxHeaderBytes: 65536}
	log.Fatal(server.Serve(listener))
}
