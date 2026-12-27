// Verify DNS, TCP and HTTPS from inside retired Debian 6 guests.
// The bundled OpenSSL predates TLS 1.2. This probe is never published.
package main

import (
	"log"
	"net/http"
	"os"
	"time"
)

func main() {
	client := http.Client{Timeout: 15 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error {
		return http.ErrUseLastResponse
	}}
	res, err := client.Get(os.Args[1])
	if err != nil {
		log.Fatal(err)
	}
	res.Body.Close()
	if res.StatusCode < 200 || res.StatusCode > 399 {
		log.Fatal(res.Status)
	}
}
