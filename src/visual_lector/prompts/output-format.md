**Hinweis**: Du bekommst fertig gerenderte Seite. Es kann sein das
Sätze am Anfang und am Ende unvollständig sind. Das ist OK.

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
      "issue": "<string: präzise Fehlerbeschreibung auf Deutsch>",
      "anchor": "<string: 1-2 Wörter aus dem Originaltext zur Lokalisation (z.B. der Anfang des fehlerhaften Satzes)>"
    }
  ]
}

```

