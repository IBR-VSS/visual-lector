**Hinweis**: Du erhältst sowohl die gerenderte Seite als Bild (mit roten
Boxen und IDs am linken Rand) als auch den extrahierten Text dieser
Boxen. Nutze den Text zur präzisen Analyse und das Bild zur
Orientierung. Es kann sein, dass Sätze am Anfang und am Ende von Boxen
unvollständig sind. Das ist OK.

**Ausgabeformat:** Antworte ausschließlich im JSON-Format. Keine
Einleitung, kein Markdown-Code-Block (außer explizit gefordert), kein
Meta-Kommentar. Die box_id ist die Nummer, die links neben der roten
Box im Rand der Seite gelistet ist.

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

