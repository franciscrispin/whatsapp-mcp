package main

import (
	"context"
	"encoding/json"
	"net/http"
	"strings"
	"time"

	"go.mau.fi/whatsmeow"
	"go.mau.fi/whatsmeow/types"
)

// maxLIDLookupBatch caps one request so a single call stays one usync query.
const maxLIDLookupBatch = 50

// LIDLookupRequest is the request body for /api/lid-lookup.
type LIDLookupRequest struct {
	Phones []string `json:"phones"`
}

// registerLIDLookupEndpoint exposes a read-only lookup of the LID WhatsApp
// uses for each phone number. It asks the WhatsApp server (usync) and lets
// whatsmeow store the phone<->LID mapping, so labels keyed by LID can be
// matched back to a number. It sends nothing to the contacts.
//
// POST /api/lid-lookup {"phones":["6591234567", ...]}
// -> {"ok":true,"results":[{"phone":"6591234567","lid":"1234@lid"}, ...]}
// A phone missing from results is not on WhatsApp or returned no LID.
func registerLIDLookupEndpoint(mux *http.ServeMux, auth func(http.HandlerFunc) http.HandlerFunc, client *whatsmeow.Client) {
	mux.HandleFunc("/api/lid-lookup", auth(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		if r.Method != http.MethodPost {
			http.Error(w, "Method not allowed", http.StatusMethodNotAllowed)
			return
		}
		var req LIDLookupRequest
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil || len(req.Phones) == 0 || len(req.Phones) > maxLIDLookupBatch {
			w.WriteHeader(http.StatusBadRequest)
			_ = json.NewEncoder(w).Encode(map[string]any{"ok": false, "message": "phones must hold 1 to 50 numbers"})
			return
		}
		if !client.IsConnected() {
			w.WriteHeader(http.StatusServiceUnavailable)
			_ = json.NewEncoder(w).Encode(map[string]any{"ok": false, "message": "not connected"})
			return
		}
		jids := make([]types.JID, 0, len(req.Phones))
		for _, p := range req.Phones {
			digits := strings.Map(func(c rune) rune {
				if c >= '0' && c <= '9' {
					return c
				}
				return -1
			}, p)
			if digits != "" {
				jids = append(jids, types.NewJID(digits, types.DefaultUserServer))
			}
		}
		ctx, cancel := context.WithTimeout(r.Context(), 30*time.Second)
		defer cancel()
		info, err := client.GetUserInfo(ctx, jids)
		if err != nil {
			w.WriteHeader(http.StatusBadGateway)
			_ = json.NewEncoder(w).Encode(map[string]any{"ok": false, "message": err.Error()})
			return
		}
		results := make([]map[string]string, 0, len(info))
		for jid, ui := range info {
			if !ui.LID.IsEmpty() {
				results = append(results, map[string]string{"phone": jid.User, "lid": ui.LID.String()})
			}
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"ok": true, "results": results})
	}))
}
