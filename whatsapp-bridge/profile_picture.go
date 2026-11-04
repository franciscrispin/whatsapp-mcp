package main

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"time"

	"go.mau.fi/whatsmeow"
	"go.mau.fi/whatsmeow/types"
)

// registerProfilePictureEndpoint exposes a read-only lookup of a contact's
// current WhatsApp profile picture URL. It sends nothing to the contact.
//
// GET /api/profile-picture?jid=6591234567@s.whatsapp.net
// -> {"ok":true,"url":"https://pps.whatsapp.net/...","id":"..."}
// -> {"ok":false,"reason":"not_set"|"hidden"|"error","message":"..."}
func registerProfilePictureEndpoint(mux *http.ServeMux, auth func(http.HandlerFunc) http.HandlerFunc, client *whatsmeow.Client) {
	mux.HandleFunc("/api/profile-picture", auth(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		if r.Method != http.MethodGet {
			http.Error(w, "Method not allowed", http.StatusMethodNotAllowed)
			return
		}
		raw := r.URL.Query().Get("jid")
		jid, err := types.ParseJID(raw)
		if raw == "" || err != nil {
			w.WriteHeader(http.StatusBadRequest)
			_ = json.NewEncoder(w).Encode(map[string]any{"ok": false, "reason": "error", "message": "valid jid is required"})
			return
		}
		if !client.IsConnected() {
			w.WriteHeader(http.StatusServiceUnavailable)
			_ = json.NewEncoder(w).Encode(map[string]any{"ok": false, "reason": "error", "message": "not connected"})
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), 15*time.Second)
		defer cancel()
		info, err := client.GetProfilePictureInfo(ctx, jid, &whatsmeow.GetProfilePictureParams{})
		switch {
		case errors.Is(err, whatsmeow.ErrProfilePictureNotSet) || (err == nil && info == nil):
			_ = json.NewEncoder(w).Encode(map[string]any{"ok": false, "reason": "not_set"})
		case errors.Is(err, whatsmeow.ErrProfilePictureUnauthorized):
			_ = json.NewEncoder(w).Encode(map[string]any{"ok": false, "reason": "hidden"})
		case err != nil:
			w.WriteHeader(http.StatusBadGateway)
			_ = json.NewEncoder(w).Encode(map[string]any{"ok": false, "reason": "error", "message": err.Error()})
		default:
			_ = json.NewEncoder(w).Encode(map[string]any{"ok": true, "url": info.URL, "id": info.ID})
		}
	}))
}
