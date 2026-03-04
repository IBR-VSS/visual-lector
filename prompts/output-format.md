**Ausgabeformat:** Antworte ausschließlich im JSON-Format. Keine
Einleitung, kein Markdown-Code-Block (außer explizit gefordert), kein
Meta-Kommentar. Die box_id ist die Nummer die links neben der roten
Box im Rand der Seite gelistet sind.

```json
{
  "findings": [
    {
      "page": <integer>,
      "box_id": <integer>,
      "issue": "<string: präzise Fehlerbeschreibung auf Deutsch>"
    }
  ]
}

```

