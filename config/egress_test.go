package main

import (
	"context"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"testing"
)

// TestRoutes covers IPv4, IPv6 and mapped addresses under the same routing policy.
func TestRoutes(t *testing.T) {
	for _, addr := range []string{"10.1.2.3", "127.0.0.1", "::1", "::ffff:127.0.0.1", "192.168.22.1", "172.27.1.2", "fd00::1", "0.0.0.0", "169.254.169.254", "100.100.100.100", "fd7a:115c:a1e0::53", "fe80::1", "224.0.0.1"} {
		if route(netip.MustParseAddr(addr)) != "" {
			t.Errorf("accepted private destination %s", addr)
		}
	}
	for _, addr := range []string{"100.64.0.1", "100.127.255.254", "fd7a:115c:a1e0::1", "::ffff:100.75.0.1"} {
		if route(netip.MustParseAddr(addr)) != "tail" {
			t.Errorf("not routed over Tailscale: %s", addr)
		}
	}
	if route(netip.MustParseAddr("1.1.1.1")) != "public" {
		t.Error("public route missing")
	}
}

// TestPeerLookup serves synthetic peer metadata without contacting a running daemon.
func TestPeerLookup(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "GET" || r.URL.Path != "/localapi/v0/status" {
			t.Error("unexpected control request")
		}
		w.Write([]byte(`{"Peer":{"1":{"DNSName":"test.example.ts.net.","TailscaleIPs":["100.75.0.1"]},"2":{"DNSName":"private.example.ts.net.","TailscaleIPs":["172.17.0.2"]}}}`))
	}))
	defer srv.Close()
	old := statusClient
	defer func() { statusClient = old }()
	statusClient = &http.Client{Transport: roundTrip(func(r *http.Request) (*http.Response, error) {
		if r.Host != "local-tailscaled.sock" {
			t.Error("unexpected authority")
		}
		return http.Get(srv.URL + r.URL.Path)
	})}
	if ip, err := peerAddress(context.Background(), "test.example.ts.net"); err != nil || ip.String() != "100.75.0.1" {
		t.Fatal("missing peer")
	}
	for _, host := range []string{"private.example.ts.net", "est.example.ts.net"} {
		if _, err := peerAddress(context.Background(), host); err == nil {
			t.Errorf("accepted %s", host)
		}
	}
}

type roundTrip func(*http.Request) (*http.Response, error)

func (f roundTrip) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }
