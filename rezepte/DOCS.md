# Rezepte

Option `liste`: die To-do-Liste, mit der die Einkaufsliste abgeglichen wird.

## Rezepte von außen eintragen

Aktion `stdin` an die App `49d93daa_rezepte` schicken, Eingabe:

    {"rezept": {"name": "Pasta", "mahlzeiten": ["Mittag"], "personen": ["Alex"],
      "kategorien": ["Pasta", "Vegetarisch"], "zeit": 20, "portionen": 2,
      "zutaten": ["250 g Spaghetti", "2 Zehen Knoblauch"], "schritte": ["Kochen."],
      "naehrwerte": {"kcal": 520, "protein": 18, "kohlenhydrate": 85, "fett": 12}}}

Mehrere gehen mit `{"rezepte": [ ... ]}`. Gleicher Name aktualisiert das vorhandene Rezept.
Nährwerte sind optional und gelten pro Portion. Unbekannte Kategorien werden unter Extras angelegt. Das Ergebnis steht im Protokoll der App.

## Rezepte von außen bearbeiten

`rezept` ist der jetzige Name, dazu kommen nur die Felder, die sich ändern:

    {"bearbeiten": {"rezept": "Pasta", "name": "Knoblauch-Pasta", "zeit": 25}}

Mehrere gehen als Liste. Listen wie `zutaten`, `schritte` und `kategorien` werden komplett ersetzt,
bei `naehrwerte` nur die genannten Werte. Foto und Wochenplan bleiben erhalten.
Ist der neue Name schon vergeben, wird die Änderung abgelehnt.

## Rezepte von außen lesen

`{"lesen": "alle"}` schreibt alle Namen ins Protokoll, `{"lesen": ["Pasta"]}` den Inhalt einzelner Rezepte.
