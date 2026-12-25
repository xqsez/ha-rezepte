# Rezepte

Option `liste`: die To-do-Liste, mit der die Einkaufsliste abgeglichen wird.

## Rezepte von außen eintragen

Aktion `stdin` an die App `local_rezepte` schicken, Eingabe:

    {"rezept": {"name": "Pasta", "mahlzeiten": ["Mittag"], "personen": ["Alex"],
      "kategorien": ["Pasta", "Vegetarisch"], "zeit": 20, "portionen": 2,
      "zutaten": ["250 g Spaghetti", "2 Zehen Knoblauch"], "schritte": ["Kochen."],
      "naehrwerte": {"kcal": 520, "protein": 18, "kohlenhydrate": 85, "fett": 12}}}

Mehrere gehen mit `{"rezepte": [ ... ]}`. Gleicher Name aktualisiert das vorhandene Rezept.
Nährwerte sind optional und gelten pro Portion. Unbekannte Kategorien werden unter Extras angelegt. Das Ergebnis steht im Protokoll der App.
