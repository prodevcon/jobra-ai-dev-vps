// Local access for the Hub and the independently paired T3 web app.
// Only the two published loopback ports are valid browser origins.
package main

import (
	"crypto/hmac"
	"crypto/pbkdf2"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"io"
	"log"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
)

// validUser matches the installer prompt. A colon would break Basic Auth parsing.
var validUser = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`)

// localUser returns the configured login name. Installations from before the
// setting existed keep the former fixed name aidev.
func localUser(value string) (string, error) {
	if value == "" {
		return "aidev", nil
	}
	if !validUser.MatchString(value) {
		return "", errors.New("invalid local user name")
	}
	return value, nil
}

// passwordCheck reads the installer's salt and derived key. Cache only a
// successful digest so polling does not repeat the expensive derivation.
func passwordCheck(record string) (func(string) bool, error) {
	raw, err := hex.DecodeString(strings.TrimSpace(record))
	if err != nil || len(raw) != 48 {
		return nil, errors.New("invalid local password record")
	}
	var mu sync.Mutex
	var cached []byte
	var retry time.Time
	return func(password string) bool {
		digest := sha256.Sum256([]byte(password))
		mu.Lock()
		defer mu.Unlock()
		if hmac.Equal(cached, digest[:]) {
			return true
		}
		if time.Now().Before(retry) {
			return false
		}
		key, err := pbkdf2.Key(sha256.New, password, raw[:16], 600000, 32)
		if err != nil || !hmac.Equal(raw[16:], key) {
			retry = time.Now().Add(time.Second)
			return false
		}
		cached = digest[:]
		return true
	}, nil
}

// endpoint accepts exactly one browser authority. T3 keeps its own session,
// including WebSocket upgrades. The Hub never receives the browser password.
func endpoint(host string, upstream *url.URL, check func(user, password string) bool) http.Handler {
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.Proxy = nil // Internal traffic must never use the host's proxy settings.
	proxy := httputil.ReverseProxy{
		Transport: transport,
		ErrorLog:  log.New(io.Discard, "", 0),
		Rewrite: func(p *httputil.ProxyRequest) {
			p.SetURL(upstream)
			p.Out.Host = host
			p.Out.Header.Del("Tailscale-User-Login")
			if check != nil {
				p.Out.Header.Del("Authorization")
				p.Out.Header.Del("Cookie")
			}
		},
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Host != host || r.URL.IsAbs() {
			http.Error(w, "Invalid host", http.StatusMisdirectedRequest)
			return
		}
		origin := r.Header.Get("Origin")
		if (origin != "" && origin != "http://"+host) || len(r.Header.Values("Origin")) > 1 ||
			(origin == "" && (r.Header.Get("Upgrade") != "" || (r.Method != "GET" && r.Method != "HEAD"))) {
			http.Error(w, "Invalid origin", http.StatusForbidden)
			return
		}
		if check != nil {
			if strings.HasPrefix(r.URL.Path, "/internal/") || r.Header.Get("Upgrade") != "" {
				http.NotFound(w, r)
				return
			}
			user, password, ok := r.BasicAuth()
			if !ok || !check(user, password) {
				w.Header().Set("WWW-Authenticate", "Basic realm=\"Jobra AI-Dev\", charset=\"UTF-8\"")
				w.Header().Set("Cache-Control", "no-store")
				http.Error(w, "Anmeldung erforderlich.", http.StatusUnauthorized)
				return
			}
		}
		proxy.ServeHTTP(w, r)
	})
}

func main() {
	record, err := os.ReadFile("/run/secrets/local_password")
	if err != nil {
		log.Fatal("missing local password file")
	}
	password, err := passwordCheck(string(record))
	if err != nil {
		log.Fatal(err)
	}
	name, err := localUser(os.Getenv("LOCAL_USER"))
	if err != nil {
		log.Fatal(err)
	}
	// Compare the name first so a wrong name never costs a key derivation.
	check := func(user, pass string) bool { return user == name && password(pass) }
	serve := func(addr, host, port, target string, auth func(user, password string) bool) {
		n, err := strconv.Atoi(port)
		if err != nil || n < 1024 || n > 65535 {
			log.Fatal("invalid published port")
		}
		upstream, _ := url.Parse(target)
		server := &http.Server{Addr: addr, Handler: endpoint(host+":"+port, upstream, auth),
			ReadHeaderTimeout: 10 * time.Second, IdleTimeout: 60 * time.Second, MaxHeaderBytes: 65536}
		log.Fatal(server.ListenAndServe())
	}
	go serve(":3773", "t3.localhost", os.Getenv("T3_PORT"), "http://workspace:3773", nil)
	serve(":8080", "127.0.0.1", os.Getenv("HUB_PORT"), "http://hub:8080", check)
}
