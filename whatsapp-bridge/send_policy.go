package main

import (
	"context"
	"errors"
	"fmt"

	"go.mau.fi/whatsmeow"
	"go.mau.fi/whatsmeow/types"
)

// contactLookup is the part of whatsmeow's contact store the send policy needs.
type contactLookup interface {
	GetContact(ctx context.Context, user types.JID) (types.ContactInfo, error)
}

// HasInboundMessage reports whether the chat holds a message from the other side.
func (store *MessageStore) HasInboundMessage(chatJID string) (bool, error) {
	var found bool
	err := store.db.QueryRow(
		"SELECT EXISTS (SELECT 1 FROM messages WHERE chat_jid = ? AND is_from_me = 0)", chatJID,
	).Scan(&found)
	return found, err
}

// checkSendAllowed limits what this linked device may message to existing
// contacts and groups (Jambo rule, 23 Dec 2026). Messaging strangers from an
// unofficial client is the quickest way to get the number banned.
//
// An existing contact is a number saved in the phone's contacts, or one that
// has messaged us before. A push name alone is not a saved contact. Broadcast
// lists, status and channels are refused, and so is anything we cannot check.
func checkSendAllowed(ctx context.Context, lids pnLookup, contacts contactLookup, messages *MessageStore, recipient string) error {
	if jid, err := types.ParseJID(recipient); err == nil && jid.Server == types.GroupServer {
		return nil
	}
	pn, lid, err := resolveContactTarget(ctx, lids, recipient)
	if err != nil && !errors.Is(err, errNoPhoneForLID) {
		return fmt.Errorf("not sent: could not check %s is an existing contact or a group: %w", recipient, err)
	}
	for _, jid := range []types.JID{pn, lid} {
		if jid.User == "" {
			continue
		}
		info, err := contacts.GetContact(ctx, jid)
		if err != nil {
			return fmt.Errorf("not sent: contact lookup failed: %w", err)
		}
		if info.FullName != "" || info.FirstName != "" {
			return nil
		}
		wrote, err := messages.HasInboundMessage(jid.String())
		if err != nil {
			return fmt.Errorf("not sent: message lookup failed: %w", err)
		}
		if wrote {
			return nil
		}
	}
	return fmt.Errorf("not sent: %s is not an existing contact (not saved, and has never messaged us). "+
		"The bridge only sends to existing contacts and groups; send this one from the phone", recipient)
}

func sendAllowed(client *whatsmeow.Client, messages *MessageStore, recipient string) error {
	return checkSendAllowed(context.Background(), client.Store.LIDs, client.Store.Contacts, messages, recipient)
}
