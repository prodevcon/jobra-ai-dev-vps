package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
)

func TestLocalPassword(t *testing.T) {
	// Python hashlib.pbkdf2_hmac fixture with the 16 bytes 00..0f as salt.
	const record = "000102030405060708090a0b0c0d0e0f79c5a18ccd225f1e60f8318c98c5f3d0871ce4f061378c6671cd7ec0f0226654"
	if _, err := passwordCheck("invalid"); err == nil {
		t.Fatal("accepted broken configuration")
	}
	check, err := passwordCheck(record)
	if err != nil || !check("test-example-only") || check("wrong") || !check("test-example-only") {
		t.Fatal("password verification or cache mismatch")
	}
}

func TestLocalUser(t *testing.T) {
	// An empty value is an installation from before the setting existed.
	for value, want := range map[string]string{"": "aidev", "Team.A": "Team.A"} {
		if got, err := localUser(value); err != nil || got != want {
			t.Fatalf("%q: got %q, %v", value, got, err)
		}
	}
	for _, value := range []string{"a:b", strings.Repeat("a", 65)} {
		if _, err := localUser(value); err == nil {
			t.Fatalf("accepted %q", value)
		}
	}
}

func TestGateway(t *testing.T) {
	const host = "127.0.0.1:8170"
	internal := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Host != host || r.Header.Get("Tailscale-User-Login") != "" || r.Header.Get("Authorization") != "" || r.Header.Get("Cookie") != "" {
			t.Error("credential or authority crossed the boundary")
		}
		io.Copy(w, r.Body)
	}))
	defer internal.Close()
	backend, _ := url.Parse(internal.URL)
	proxy := endpoint(host, backend, func(user, pass string) bool { return user == "aidev" && pass == "test-only" })
	for _, tc := range []struct {
		authority, origin, path, user string
		want                          int
	}{
		{host, "http://" + host, "/api/tasks", "aidev", 200},
		{host, "http://" + host, "/api/tasks", "", 401},
		{host, "http://" + host, "/api/tasks", "other", 401},
		{"unknown.invalid", "http://" + host, "/api/tasks", "aidev", 421},
		{host, "", "/api/pair", "aidev", 403},
		{host, "http://t3.localhost:8171", "/api/tasks", "aidev", 403},
		{host, "http://" + host, "/internal/tick", "aidev", 404},
	} {
		req := httptest.NewRequest("POST", tc.path, strings.NewReader("payload"))
		req.Host = tc.authority
		if tc.user != "" {
			req.SetBasicAuth(tc.user, "test-only")
		}
		req.Header.Set("Origin", tc.origin)
		req.Header.Set("Cookie", "private=1")
		req.Header.Set("Tailscale-User-Login", "demo@example.invalid")
		reply := httptest.NewRecorder()
		proxy.ServeHTTP(reply, req)
		if reply.Code != tc.want || tc.want == 200 && reply.Body.String() != "payload" {
			t.Fatalf("%v: status %d", tc, reply.Code)
		}
	}
}

func TestT3SessionAndOrigin(t *testing.T) {
	const host = "t3.localhost:8171"
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Host != host {
			t.Error("T3 browser authority changed")
		}
		if r.Header.Get("Authorization") != "Bearer test-only" || r.Header.Get("Cookie") != "session=test" {
			t.Error("T3 session lost")
		}
		w.WriteHeader(http.StatusNoContent)
	}))
	defer upstream.Close()
	backend, _ := url.Parse(upstream.URL)
	handler := endpoint(host, backend, nil)
	req := httptest.NewRequest("GET", "/api/projects", nil)
	req.Host = host
	req.Header.Set("Cookie", "session=test")
	req.Header.Set("Authorization", "Bearer test-only")
	reply := httptest.NewRecorder()
	handler.ServeHTTP(reply, req)
	if reply.Code != 204 {
		t.Fatal(reply.Code)
	}
	for _, other := range []string{"127.0.0.1:8171", "localhost:8171", "other.localhost:8171", "t3.localhost:8170"} {
		req.Host = other
		reply = httptest.NewRecorder()
		handler.ServeHTTP(reply, req)
		if reply.Code != http.StatusMisdirectedRequest {
			t.Fatalf("accepted %s", other)
		}
	}
	req.Host = host
	req.Header.Set("Origin", "http://"+host)
	req.Header.Set("Connection", "Upgrade")
	req.Header.Set("Upgrade", "websocket")
	reply = httptest.NewRecorder()
	handler.ServeHTTP(reply, req)
	if reply.Code != http.StatusNoContent {
		t.Fatal("same-origin upgrade did not reach T3")
	}
	for _, origin := range []string{"", "http://127.0.0.1:8170", "http://127.0.0.1:8171", "http://other.localhost:8171", "https://example.invalid"} {
		req.Header.Set("Origin", origin)
		reply = httptest.NewRecorder()
		handler.ServeHTTP(reply, req)
		if reply.Code != 403 {
			t.Fatal(reply.Code)
		}
	}
}
