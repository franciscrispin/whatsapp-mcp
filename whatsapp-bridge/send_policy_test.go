package main

import (
	"context"
	"errors"
	"testing"
	"time"

	"go.mau.fi/whatsmeow/types"
)

type fakeContacts struct {
	byJID map[string]types.ContactInfo
	err   error
}

func (f fakeContacts) GetContact(_ context.Context, jid types.JID) (types.ContactInfo, error) {
	return f.byJID[jid.String()], f.err
}

func TestCheckSendAllowed(t *testing.T) {
	ms := newTestMessageStore(t)
	defer func() { _ = ms.Close() }()
	add := func(id, chat string, fromMe bool) {
		t.Helper()
		if _, err := ms.db.Exec("INSERT INTO messages (id, chat_jid, sender, content, timestamp, is_from_me) VALUES (?, ?, '', 'hi', ?, ?)",
			id, chat, time.Now(), fromMe); err != nil {
			t.Fatal(err)
		}
	}
	add("1", "6590000002@s.whatsapp.net", false) // wrote to us, not saved
	add("2", "6590000003@s.whatsapp.net", true)  // we wrote, no reply
	add("3", "333@lid", false)                   // wrote to us, number hidden
	lids := fakePNs{"6590000004": "444"}
	contacts := fakeContacts{byJID: map[string]types.ContactInfo{
		"6590000001@s.whatsapp.net": {Found: true, FullName: "Saved"},
		"444@lid":                   {Found: true, FirstName: "Saved under LID"},
		"6590000005@s.whatsapp.net": {Found: true, PushName: "Stranger"},
	}}
	cases := []struct {
		name, to string
		ok       bool
	}{
		{"group", "1203630@g.us", true},
		{"saved contact", "6590000001", true},
		{"saved contact as JID", "6590000001@s.whatsapp.net", true},
		{"saved under the LID", "+6590000004", true},
		{"wrote to us", "6590000002", true},
		{"wrote to us, hidden number", "333@lid", true},
		{"only we wrote", "6590000003", false},
		{"push name only", "6590000005", false},
		{"stranger", "6590000009", false},
		{"unknown LID", "999@lid", false},
		{"status", "status@broadcast", false},
		{"broadcast list", "123@broadcast", false},
		{"channel", "123@newsletter", false},
		{"empty", "", false},
	}
	for _, c := range cases {
		if err := checkSendAllowed(context.Background(), lids, contacts, ms, c.to); (err == nil) != c.ok {
			t.Errorf("%s (%q): err = %v, want allowed = %v", c.name, c.to, err, c.ok)
		}
	}
	broken := fakeContacts{err: errors.New("locked")}
	if err := checkSendAllowed(context.Background(), lids, broken, ms, "6590000001"); err == nil {
		t.Error("a failed lookup must refuse the send")
	}
}
