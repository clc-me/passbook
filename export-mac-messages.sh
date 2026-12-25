#!/bin/sh
# Saves your one-to-one Messages history as a CSV for contacts.html.
# Read-only: it never changes Messages. The file stays on this Mac.
# Usage: sh export-mac-messages.sh [chat.db] [output.csv]
# Needs: System Settings > Privacy & Security > Full Disk Access > Terminal.
set -eu
umask 077
db=${1:-"$HOME/Library/Messages/chat.db"}
out=${2:-"$HOME/Desktop/messages.csv"}

# Group chats are skipped: being in a group together isn't talking to someone.
# Newer macOS often leaves "text" empty and keeps the words in attributedBody.
sqlite3 -readonly -csv -header "$db" > "$out" <<'SQL'
WITH solo AS (
  SELECT chat_id, MIN(handle_id) AS handle_id
  FROM chat_handle_join GROUP BY chat_id HAVING COUNT(*) = 1
)
SELECT DISTINCT m.ROWID AS id,
  CASE WHEN m.date > 100000000000 THEN m.date / 1000000000 ELSE m.date END + 978307200 AS date,
  h.id AS address,
  CASE m.is_from_me WHEN 1 THEN 'sent' ELSE 'received' END AS direction,
  COALESCE(m.text, '') AS text,
  CASE WHEN COALESCE(m.text, '') = '' THEN hex(m.attributedBody) ELSE '' END AS body_hex
FROM message m
JOIN chat_message_join j ON j.message_id = m.ROWID
JOIN solo s ON s.chat_id = j.chat_id
JOIN handle h ON h.ROWID = s.handle_id
WHERE m.associated_message_type = 0 OR m.associated_message_type IS NULL;
SQL
echo "Saved $out - load it in contacts.html, then delete it when you're done."
