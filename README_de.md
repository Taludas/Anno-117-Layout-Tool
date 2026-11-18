# Anno 117 Layout Tool

Ein kachelbasierter Layout-Planer für **Anno 117: Pax Romana**. Plane deine Stadtbezirke und Produktionsketten offline, visualisiere Wirkungsradien und Straßenreichweiten und exportiere dein fertiges Layout als PNG - oder als **Stempel**, den du direkt in Anno 117 platzieren kannst.

![Thumbnail](thumbnail_de.jpg)

---

## Voraussetzungen

**Standalone-Executable** (Windows only):
Ladet die exe Datei aus der neuesten Release-Version herunter. Speichert sie an einem beliebigen Ort auf eurem PC und führt sie aus.

**Commandline**:
- Python 3.10+
- Tkinter (unter Windows im Python-Standard-Bundle enthalten; unter Linux: `python3-tk`)
- Pillow - `pip install Pillow`

```
pip install -r requirements.txt
python main.py
```

**Spieldaten nach einem Spiel-Update aktualisieren** (beim Start aus dem Quellcode):
- `python update_game_data.py --game-version <Version>` - erledigt alles Folgende in einem Durchgang, direkt aus dem installierten Spiel: extrahiert die geänderten Archive mit dem [Asset Extractor](https://github.com/anno-mods/asset-extractor) (erwartet neben diesem Ordner, mit uv eingerichtet), lässt dessen Layout-Tool-Konverter nach `data/` schreiben (Gebäude und ihre Größen, Baumenü, Waren, Effekte, Items, Bedürfnisse), kopiert geänderte oder neue Inseldateien nach `island_files/` und extrahiert nur diese Inseln neu, aktualisiert die Icons und prüft die Spielwerte, die die Planer verwenden (Wassermengen, Kapazitäten, Radien, Küstengebäude, Bauplatz-Assets), gegen die neue `assets.xml`. Extrahiert werden nur Archive, die sich seit dem letzten Lauf geändert haben (`--full` für alle); `--steps` führt einzelne Schritte aus, `--build` baut die exe neu. Alte Datendateien landen in `update_backups/`, ein Bericht der Änderungen in `update_reports/`.
- `python extract_icons.py` - extrahiert alle von der App genutzten Icons neu aus dem installierten Spiel (DDS → PNG, 128×128). Benötigt RdaConsole; der Spielordner mit `--game-dir` geändert werden.
- `python extract_islands.py --info-dir <Ordner mit .a7minfo-Dateien>` - erzeugt `data/island_data.json` neu aus den Inseldateien in `island_files/` (`--only <Insel> …` extrahiert nur diese Inseln neu).

---

## Features

### Benutzeroberfläche & Navigation

- **Duales Raster** - 90°-Raster und optionales 45°-Diagonalraster wie im Spiel; 45° Grid einschaltbar über das Ansicht-Menü oder die Checkboxen unten rechts
- **Schwenken** - mittlere Maustaste gedrückt halten und ziehen
- **Zoomen** - Mausrad
- **An Layout anpassen** - **Pos1**-Taste oder Ansicht → *Layout in Ansicht einpassen*
- **Hell-/Dunkelmodus** - im Ansicht-Menü umschaltbar, wird sitzungsübergreifend gespeichert
- **Overlay-Checkboxen** (unten rechts):
  - 45°-Raster
  - Straßen-/Kanal-Icons & Umrisse
  - Modul-Icons
  - Modul-Rechteckfüllung aktivieren
  - Grade-Straßen-Werkzeug aktivieren
  - Villa/Offizium-Radius - zeigt den Radius jeder platzierten Gouverneursvilla/jedes Offiziums dauerhaft an
  - Reichweiten-Hervorhebung - hebt Gebäude innerhalb eines Villa-/Offizium-Radius neonblau hervor
  - Ceres: +50% Farm Fields - plant mit aktivem Effekt *Ceres‘ Segen: Vervactors Pflug*: Farmen und Plantagen erlauben 50 % mehr Modulfläche

---

### Gebäudeplatzierung

Klicke ein Gebäude im Baumenü an, um den Baumodus zu aktivieren (Gebäude hängen an einem Fadenkreuz-Cursor). Eine **Vorschau** folgt dem Mauszeiger; **rote Kollisionsfarbe** signalisiert eine blockierte Position. Ein Klick auf die Benutzeroberfläche platziert das Gebäude an einer freien Stelle - der Baumodus bleibt für wiederholtes Setzen aktiv.

- **Esc** oder **Rechtsklick** beendet den Baumodus
- **Doppelklick** auf ein platziertes Gebäude kehrt in den Baumodus für denselben Typ in der selben Rotation zurück (Pipette)

#### Rotation

| Taste | Aktion |
|-------|--------|
| `.` | 45° im Uhrzeigersinn |
| `,` | 45° gegen den Uhrzeigersinn |
| Mittlere Maustaste (kein Ziehen) | 45° im Uhrzeigersinn |

Alle acht Orientierungen (0°–315°, in 45°-Schritte) werden unterstützt. Gebäude rasten automatisch in die korrekte Grid-Familie ein.

- **1×1-Farmfelder** drehen nur in 90°-Schritten - das Spiel schneidet 45°-Felder ab, die mit 90°-Feldern gemischt werden, und 90°-Felder mit automatischen Halb-/Viertelkacheln füllen jede Fläche. Weiden und größere Felder (z. B. Lotus) behalten alle acht Ausrichtungen.
- **Diagonale Straßen, Aquädukte, Kanäle, Mauern, Hecken und Tore** rasten auf Kachelmitten ein - die einzigen Positionen, an denen das Spiel sie bauen kann.

#### Komfort-Baumodi

| Modus | Aktivierung | Verhalten |
|-------|------------|-----------|
| Netz-Werkzeug | Straße, Aquädukt, Kanal, Mauer, Palisade oder Hecke auswählen, dann ziehen | Platziert Kacheln entlang des Ziehpfades; höherwertige Straßen verdrängen niederwertige automatisch (Dirt < Paved < Marble) |
| Wohnblock-Werkzeug | Wohngebäude auswählen, dann ziehen | Füllt einen max. 2 Gebäude breiten, beliebig langen Block entlang der Zugrichtung |
| Modul-Rechteckfüllung | Checkbox *Modul-Rechteckfüllung* aktivieren | Anker → Ecke ziehen, um ein Rechteck mit Feldern oder Modulen zu füllen; wächst von der Farm aus nach außen |
| Gerade-Linie-Werkzeug | Checkbox *Grade-Straßen-Werkzeug* aktivieren | Erster Klick setzt Startpunkt; zweiter Klick verlegt eine gerade Reihe bis zum Endpunkt (Straßen, Aquädukte, Kanäle, Mauern, Hecken) |

#### Farmfelder

Farmfelder folgen den Regeln des Spiels - ein Layout, das im Tool stimmt, kommt auch im Spiel so heraus:

- **Halbe und Viertelkacheln** - wo eine Feldkachel mit einem 45°-Gebäude, einer Straße oder einem Aquädukt kollidieren würde, werden nur die freien Dreiecke gesetzt, damit Felder sauber an diagonale Straßen und Häuser grenzen. Aquäduktbögen dürfen Felder überspannen.
- **Nur kantenverbundene Felder** - das Spiel behält nur den Teil eines Feldes, der über Kanten mit der Farm verbunden ist. Teile, die nur an einer Ecke anliegen, werden nicht platziert; bestehende werden im Gebäudepanel als *Cut off* angezeigt.
- **Modullimit nach Fläche** - das Limit zählt die bedeckte Fläche (eine halbe Kachel zählt 0,5). Die Platzierung stoppt am Limit; das Panel zeigt zusätzlich den (abgerundeten) Wert, den das Spiel anzeigt.
- **Flussufer-Farmen (Aegyptus)** - Hafer-, Weizen-, Gersten-, Flachs-, Sesam- und Hanffarmen werden automatisch zur Flussufer-Variante, wenn sie überwiegend auf Flussufer-Kacheln stehen; das Gebäudepanel hat einen Schalter zum Wechseln der Variante. Reine Flussufer-Gebäude (z. B. Schlammtrockner, Schilffelder) lassen sich nur auf Flussufer-Kacheln platzieren, und Perlenmacher, Wildgansjäger und Großwildjäger zählen nur Flussufer-Kacheln als freie Fläche.
- **Modulradius** - Module mit Bauradius (z. B. Weiden) müssen mit ihrer Mitte im Radius der Farm liegen.

---

### Auswahl & Mehrfachauswahl

| Aktion | Verhalten |
|--------|-----------|
| Linksklick | Einzelnes Gebäude auswählen |
| Strg+Klick | Gebäude zur Auswahl hinzufügen / daraus entfernen |
| Shift+Klick | Gebäude zur Auswahl hinzufügen (Verkettung) |
| Klick+Ziehen auf leerer Benutzeroberfläche | Alle Gebäude im Rechteck auswählen |
| Strg+A | Alle auswählen |
| Rechtsklick | Auswahl aufheben / Baumodus beenden |

---

### Kopieren, Einfügen & Verschieben

| Kürzel | Aktion |
|--------|--------|
| Strg+C | Ausgewählte Gebäude kopieren |
| Strg+V | Einfügen - einzelnes Gebäude: Baumodus; mehrere Gebäude: Gruppenvorschau folgt dem Cursor |
| M | **Verschiebemodus** - hebt die Auswahl aus dem Layout heraus; Klick zum Platzieren an neuer Position; Esc stellt Originale wieder her |

Mehrgebäude-Gruppen bewahren Typ, Rotation und relativen Abstand jedes Gebäudes. Vor dem Platzieren kann die Gruppe rotiert werden:

- **Ohne Straßen oder 1×1-Felder in der Auswahl** - Rotation in 45°-Schritten
- **Mit Straßen oder 1×1-Feldern in der Auswahl** - Rotation in 90°-Schritten (siehe *Bekannte Probleme*)

Beim Ziehen einer Mehrfachauswahl bewegt sich die gesamte Gruppe **starr als Block**: Wenn ein Gebäude kollidieren würde, bleibt die ganze Gruppe stehen.

---

### Straßen-Werkzeuge

#### Straßentausch (Shift+U)

Eine einzelne Straßenkachel auswählen und **Shift+U** drücken. Ein kleines Popup listet alle anderen Straßentypen für dieselbe Region auf. Die Auswahl ersetzt **alle** Kacheln des ursprünglichen Straßentyps im Layout auf einen Schlag.

#### Effektradien & Straßenreichweite

Wenn ein Gebäude mit Effektradius ausgewählt oder in der Vorschau ist:

- **Goldener gestrichelter Ring** - Effektradius für Produktionsgebäude/Straßenkacheln, die innerhalb des "Entfernungsbudgets" für das öffentliche Gebäude erreichbar sind
- **Grüner gestrichelter Ring** - Einflussradius für Gebäude mit freien Kacheln im Radius (Forstwirtschaft & Anbau)
- **Hellblauer Ring** - Modulbauradius (Tier-Farmen)
- **Vom Effekt betroffene Gebäude werden grün hervorgehoben**: Straßen und Module/Felder sind vom Effekt ausgenommen
- **Attributboni** werden pro Gebäude innerhalb der Reichweite aufgeführt (Zufriedenheit, Geld, Bevölkerung usw.), einschließlich der Boni, die durch öffentliche Gebäude (z. B. Taverne, Markt) gewährt werden.

**Stapeln von Effekten** entspricht dem Spiel: Positive Boni eines Gebäudes stapeln sich nie zwischen Gebäuden desselben Typs (zwei Bäckereien addieren ihren Geld-Bonus nicht auf einem Haus, das von beiden erreicht wird), aber negative Effekte stapeln sich (dasselbe Haus erhält trotzdem den Brandschutz-Malus von beiden Bäckereien).

Die Straßenreichweite berücksichtigt die Straßenqualität: Gepflasterte Straßen und Marmorstraßen kosten 1,5× weniger Wegpunkte, was die Reichweite gegenüber Feldwegen um 50 % erhöht.

Aktive **Tech-Effekte**, die die Reichweite eines Gebäudes erhöhen (z. B. *Attraktive Märkte* +25 %), werden in Echtzeit in der Reichweitenanzeige und im Reichweitenzähler angezeigt.

#### Villa- & Offizium-Radius-Werkzeuge

Gouverneursvillen und Offizien haben eigene Overlay-Werkzeuge, da sich ihre Wirkungsbereiche im Spiel niemals überschneiden dürfen:

- **Platzierung wird blockiert**, wenn der Radius einer neuen Villa/eines Offiziums den Radius einer bereits platzierten Villa/eines Offiziums überschneiden würde - in beide Richtungen geprüft.
- Beim Platzieren einer Villa oder eines Offiziums werden die Radien **aller anderen platzierten Villen und Offizien** gleichzeitig angezeigt.
- Die Checkbox **Villa/Offizium-Radius** zeigt den Radius jeder platzierten Villa/jedes Offiziums dauerhaft an, unabhängig von der Auswahl.
- Die Checkbox **Reichweiten-Hervorhebung** hebt jedes Gebäude innerhalb eines Villa-/Offizium-Radius neonblau hervor; die Auswahl einer einzelnen Villa/eines Offiziums zeigt deren eigene Reichweite immer auf diese Weise an, auch wenn die Checkbox deaktiviert ist.

Beim Platzieren eines Gebäudes mit freien Kacheln im Radius (Forstwirtschaft, Anbau) wird ebenso der Einflussradius aller anderen solchen Gebäude auf der Karte gleichzeitig angezeigt, unabhängig vom Gebäudetyp, um Überschneidungen zu vermeiden.

#### Villa- & Offizien-Planer

**Island ▸ Villa & Officia Planner…** sucht Positionen für Villa und Offizien, die möglichst viele Landkacheln der Insel abdecken:

1. Position der Villa wählen: die bereits platzierte Villa, eine auf der Karte gewählte Position oder ein Vorschlag. Mit **Keep placed Villa** (standardmäßig an) ist eine bereits platzierte Villa die Basis, Vorschläge entfallen. **Pick Position on Map…** blendet den Dialog aus, bis du eine Position anklickst; ein Klick auf eine platzierte Villa übernimmt diese so, wie sie steht (Esc oder Rechtsklick bricht ab). Die Vorschläge: beste Gesamtabdeckung, meiste Berg- oder Flussslots im eigenen Kreis der Villa, der ganze Plan (Villa und Offizien) mit den meisten Berg- oder Flussslots, meiste Küsten- und Hafenkacheln, meiste Marschkacheln auf Albion, meiste Uferkacheln auf Aegyptus. Die Checkbox **45° grid** schaltet den ganzen Plan zwischen den beiden Rastern um.
2. **Calculate Officia** platziert nach den Blockierregeln des Spiels so viele Offizien wie möglich um sie herum. Das Ergebnis bleibt eine Vorschau, bis du auf **Apply to Layout** klickst (ein Rückgängig-Schritt). Eine erneute Berechnung verbessert dasselbe Layout weiter.

Auf Aegyptus und Albion legt die Einstellung **Cover** fest, was zählt: alle Landkacheln, Uferkacheln oder Marschkacheln.

Radien dürfen sich berühren, aber nicht überschneiden. Villen bleiben von Marsch und Flussufer fern, Offizien vom Flussufer, beide von Küstenkacheln außer der Reihe direkt am normalen Land. Offizien dürfen auf Albions Marsch stehen, das Spiel verlangt aber, dass sie vorher mit Kanälen trockengelegt wird (der Planer zeigt an, wie viele das betrifft). Küsten- und Hafenkacheln zählen nicht zur Abdeckung. Bestehende Gebäude blockieren Positionen, der Planer eignet sich also am besten für eine leere Insel, die du danach als Stempel speicherst.

Sobald eine Villa oder ein Offizium auf einer Insel steht, zeigt der Abschnitt **Item Coverage** im Layout-Info-Panel, was sie abdecken: Land-, Küsten- und Hafen-, Marsch- (Albion) bzw. Uferkacheln (Aegyptus) sowie Berg- und Flussslots, die Villa allein in Klammern. Gezählt wird genauso wie im Planer.

---

#### Depot-Planer

**Island ▸ Depot Planner…** (Latium und Albion) bringt so viele Depots wie möglich in jedem Hafenbereich der Insel unter oder legt zuerst eine Reihe Handelsstege an der Seeseite an, mit den Depots dahinter. Gebäude auf der Karte bleiben stehen, Kais dürfen darunter liegen. Das Ergebnis bleibt eine Vorschau, bis du es übernimmst; jedes Depot braucht im Spiel eine Depot-Genehmigung, und der Planer warnt, wenn ein Plan ein Hafengebäude vom offenen Meer abschneidet. Hake ein Hafengebiet in der Liste ab, um es aus der Vorschau und aus **Ins Layout übernehmen** herauszulassen.

---

#### Planer für öffentliche Gebäude

**Island ▸ Public Building Planner…** platziert öffentliche Gebäude und Schreine (Markt, Forum, Thermen, Stadtwache, Zisterne, Schreine, …; nicht Amphitheater und Hippodrom, die ohnehin die ganze Insel erreichen) so, dass sie mit möglichst wenigen Gebäuden möglichst viel Wohnfläche der Insel erreichen. Ihre Reichweite läuft entlang der Straßen, nicht im Kreis, deshalb legt der Planer zuerst ein **Hilfsstraßenraster** um leere Häuserblöcke auf das freie Land:

1. **House blocks** legt die Blockgröße fest (Breite × Länge in Kacheln, Wohnhäuser sind 3×3; Standard 6 × 9), **Offset** die Verschiebung; **Auto Align** verschiebt das Raster so, dass die meisten vollständigen Blöcke passen. Wähle **Dirt** oder **Paved** (gepflasterte Straßen reichen 1,5-mal so weit). Straßen auf der Karte gehören zum Netz. **45° grid** plant Straßen, Blöcke und Gebäude stattdessen im 45°-Raster (dort gehören nur 45°-Straßen auf der Karte zum Netz).
2. Wähle das Gebäude (die Liste ist nach Straßenreichweite sortiert, die längste zuerst) und klicke auf **Calculate**. **Street range** lässt sich für Reichweiten-Upgrades und Items erhöhen; **Each building must add at least** verlangt von jedem Gebäude einen Anteil (Standard 25 %) dessen, was ein Gebäude auf freier Fläche erreicht, damit der Plan schwer erreichbare Ecken nicht mit Gebäuden füllt, die kaum etwas erreichen: ein höherer Anteil heißt weniger Gebäude, ein niedrigerer erreicht mehr der letzten Kacheln. Die Vorschau zeigt die Hilfsstraßen (braun), erreichte (grün) und nicht erreichte Wohnfläche (rot); **Calculate Again** verbessert das Ergebnis weiter.
3. **Apply to Layout** platziert nur die Gebäude (ein Rückgängig-Schritt), nicht die Hilfsstraßen. Danach springt die Liste zum nächsten Gebäude: plane die mit der größten Reichweite zuerst, denn jedes übernommene Gebäude blockiert den nächsten Plan. Die Rastereinstellungen bleiben für die Insel erhalten, und Gebäude derselben Art auf der Karte zählen mit ihrer Reichweite mit.

Gebäude dürfen über Hilfsstraßen stehen (die Straßen im Spiel führen dann um sie herum); ihre Reichweite wird ohne diese Straßen gemessen. Auf dem Flussufer stehen keine Wohnhäuser, deshalb bleiben öffentliche Gebäude, Wohnfläche und Hilfsstraßen davon fern, und Reichweite dort zählt nicht (selbst gebaute Straßen dort gehören weiter zum Netz). Marsch zählt wie anderes Land, da sie trockengelegt und bebaut wird. Gebäude, die nur auf einem Bauplatz stehen, wie das Felsgrab auf einem Bergbauplatz, werden angeboten, wenn die Insel freie Bauplätze ihrer Art hat: Der Planer ermittelt, welche Bauplätze die meiste Wohnfläche erreichen, jeweils über eine kurze Zufahrtsstraße zum Hilfsstraßennetz. Auf einer aus den Spieldateien geladenen Insel nutzt er zuerst die immer vorhandenen Bauplätze und einen zufälligen Bauplatz nur für Wohnfläche, die jene nicht erreichen (die Ergebnisliste kennzeichnet ihn, da der Kartengenerator ihn weglassen kann); auf einer Spielstand-Insel nur die freien Bauplätze, die dieser Spielstand wirklich hat.

#### Aquädukt-Planer (Latium, Albion)

**Insel ▸ Aquädukt-Planer…** öffnet den Planer für öffentliche Gebäude mit der **Zisterne**, die Wasser braucht. Der Plan hat zwei Stufen: Zuerst werden die Zisternen für die beste Straßenabdeckung gesetzt, wie bei jedem öffentlichen Gebäude; dann verbinden Aquädukte sie zu gemeinsamen Netzen und führen zu **Quellreservoirs** auf freien Minen-Bauplätzen. Ein Quellreservoir liefert 100 Wasser, eine Zisterne braucht 10, also versorgt ein Reservoir zehn Zisternen; Netze, die sich berühren, addieren ihre Quellen. Die Aquädukte laufen, wo möglich, über die Hilfsstraßen (Aquädukte überspannen Straßen), damit die Häuserblöcke frei bleiben, und schließen in der Mitte einer Seite an Zisterne oder Reservoir an. **Max. neue Quellreservoirs** begrenzt die Reservoirs (standardmäßig ohne Grenze); Zisternen, die kein Wasser erreicht, werden weggelassen, und die Abdeckung wird ohne sie gezählt. In Albion bleiben die Zisternen vom Sumpf fern, außer **Zisternen dürfen im Sumpf stehen** ist angehakt; dann dürfen auch die Aquädukte den Sumpf queren (er wird trockengelegt). **Ins Layout übernehmen** baut Zisternen, Reservoirs und Aquädukte in einem Rückgängig-Schritt.

---

#### Bewässerte und entwässerte Fläche

Die Überlagerung **Watered/Drained Area** (standardmäßig an) zeigt zusätzlich zum üblichen Radius bzw. zur Straßenreichweite, was die Wassergebäude auf der Karte erreichen: auf Aegyptus das von Wasserkanälen (8 Kacheln um jedes Kanalstück) und Ägyptischen Zisternen (15 Kacheln um die Zisterne) bewässerte Trockenland, auf Albion die von Entwässerungskanälen (8 Kacheln) trockengelegte Marsch. Das sind die Ausbreitungswerte des Spiels (Bewässerungskonfiguration in assets.xml).

#### Marsch-Entwässerungsplaner (Albion)

**Island ▸ Marsh Drainage Planner…** setzt auf jeden Marsch-Slot der Insel ein Schleusentor und legt von dort Entwässerungskanäle, um so viel Marsch wie möglich trockenzulegen. Jedes Tor füllt bis zu seinem Kanallimit (75 Stück, plus die Technologie **Raising Sluices** +80 und weitere Boni unter **Other**); ein Kanal verlässt das Tor am mittleren Feld einer Seite, und Netze, die sich berühren, addieren ihre Limits, sodass ein Tor mit wenig Marsch seine Kanalstücke einem Nachbarn leihen kann. Jedes Kanalstück muss eine einstellbare Zahl neuer Kacheln hinzufügen (Standard 6), damit der Plan mit möglichst wenigen Stücken möglichst viel Marsch abdeckt, statt Kanäle nebeneinander zu legen. Funktioniert im 90°- oder im **45°-Raster**. Das Ergebnis bleibt eine Vorschau; **Apply to Layout** baut Tore und Kanäle in einem Rückgängig-Schritt.

#### Bewässerungsplaner (Aegyptus)

**Island ▸ Watering Planner…** bewässert so viel Trockenland wie möglich (fruchtbarer Boden und Flussufer brauchen es nicht), im 90°- oder im **45°-Raster**, mit einer von zwei Methoden:

- **Wasserkanäle aus Wasserbecken:** Wasserbecken stehen an der Küste und füllen jeweils bis zu ihrem Kanallimit (75, plus die Technologie **Waterway Wisdom** +5 je Erforschung (sie ist wiederholbar: gib an, wie oft du sie erforscht hast), Sobeks **Life-Giving Waters** +20, der Spezialist **Thutmoses, Watcher of Waterways** +50 / +100 verstärkt, und **Other**). Der Kanal verlässt das Becken am mittleren Feld einer kurzen Seite; sich berührende Netze addieren ihre Limits, sodass mehrere Becken ein Netz weit ins Landesinnere tragen. Becken auf der Karte werden zuerst genutzt; ein neues kommt hinzu, solange es mindestens den eingestellten Anteil (Standard 25 %) dessen bewässert, was das beste schafft.
- **Ägyptische Zisternen aus Norias:** Zisternen kommen dorthin, wo sie am meisten neues Trockenland bewässern (jede muss den eingestellten Anteil der Fläche einer vollen Zisterne erreichen, Standard 50 %, damit sie nicht zu dicht stehen), dann werden sie auf kürzestem Weg zu gemeinsamen Aquäduktnetzen verbunden, und jedes Netz bekommt so viele Norias an der Küste, wie seine Zisternen brauchen (eine Noria liefert 100 Wasser, eine Zisterne braucht 20, also fünf Zisternen pro Noria). Aquädukte schließen an Zisternen und Norias in der Mitte einer Seite an; sie werden zuerst als gerade Linien gelegt, dann rückt jede Zisterne neben ihre Linie, sodass die Linie an einer Seite entlang am Anschlusspunkt vorbeiläuft, statt um die Zisterne herumzuführen. Im 45°-Raster stehen die Zisternen ebenfalls in 45°. Aquädukte, die sich treffen, verbinden ihre Netze. Aquädukthöhen werden nicht geprüft.

**At most this many new Water Basins / Norias** begrenzt die Gebäude an der Küste (standardmäßig ohne Grenze); der Plan bewässert dann mit ihnen das lohnendste Land. Bereits von Kanälen und Zisternen auf der Karte bewässertes Land zählt als abgedeckt, die beiden Methoden lassen sich also kombinieren. Wasserbecken und Schleusentore auf der Karte führen ihre vorhandenen Kanäle weiter; Trockenland und Marsch zählen auch dort, wo Gebäude oder Felder stehen, und Kanäle und Aquädukte dürfen über das Flussufer führen.

---

### Gebäudeslots

Die Berg-, Fluss- und Marschslots der Insel werden aus den Inseldateien des Spiels gelesen und auf der Insel angezeigt: **M** / **R** / **S**, durchgezogener Rahmen für feste Slots, gestrichelt für zufällige Slots, die der Kartengenerator aktivieren kann oder nicht. Eine aus einem Spielstand importierte Insel zeigt nur die Slots, die es in diesem Spiel wirklich gibt. Mit geladener Insel lassen sich Minen, Steinbrüche, Flussgebäude und Albions Schleusentor nur auf einem Slot ihrer Art platzieren; sie rasten an einem freien Slot in Cursornähe ein, mit dessen exakter Position und Ausrichtung. Die Checkbox **Building Slots** blendet nur die Markierungen aus.

### Küstenkacheln

Küstenkacheln werden sandfarben dargestellt. Küstengebäude (Handelskontor, Fischerhütte, Kai usw.) stehen nur auf Küsten- und Hafenkacheln; auf Aegyptus müssen sie eine Küstenkachel berühren, auch Depots und Handelsstege. Normale Gebäude bleiben von Küstenkacheln fern, außer der Reihe direkt am normalen Land; Straßen, Mauern, Türme, Aquädukte und Ornamente dürfen beides nutzen. Die Inseldateien enthalten kein Küstenraster, daher werden die Kacheln aus dem Gelände abgeleitet: niedriges Land bis 5 Kacheln vom Hafen entfernt. Das passt zu etwa 99 % der Gebäude in den getesteten Spielständen, eine Kachel am Rand kann also vom Spiel abweichen.

Spielstand-Importe werden so übernommen, wie sie sind. Stempel aus dem Spiel überspringen die Küsten- und Uferregeln, alles andere gilt weiter: Gelände, Slots und Überschneidungen mit anderen Gebäuden, auch den eigenen Teilen des Stempels.

### Aegyptus-Flussufer

Ufergebäude müssen mit allen Kacheln auf dem Flussufer stehen, alle anderen Gebäude dürfen keine Uferkacheln belegen. Farmen und Lagerhäuser mit dem Normal-/Ufer-Umschalter stehen ganz auf dem einen oder dem anderen und werden beim Platzieren zur passenden Variante. Straßen und Mauern dürfen das Ufer queren.

---

### Baumenü

- **Regions-Tabs** - Latium / Albion / Aegyptus, jeweils mit Regions-Icon; wechselt den gesamten Gebäudesatz
- **Klassen-Tabs** - Liberti, Plebejer, Equites, Patrizier (Latium) / Wanderer, Schmiede, Älteste, Merkatoren, Adlige (Albion) / Kornleser, Töpfer, Priester, Schreiber, Gymnasiarchen (Aegyptus)
- **Feste Tabs** - Materialien, Infrastruktur, Ornamente, **Stempel** (siehe *Stempel* unten)
- **Schnellzugriff-Leiste** (je Region) - Straße, Gepflasterte Straße, Marmorstraße, Wohngebäude, Lagerhaus, Stadtwachen
- **Produktionsketten-Popups** - zeigt den vollständigen Produktions-Baum; Klick auf ein Produkt wählt es zur Platzierung aus. Gebäude, die in einer anderen Region gebaut werden müssen, sind ausgegraut und tragen das Abzeichen dieser Region.
- **Kategorie-Popups** - verschachtelte Popups für Unterkategorien, z.B. bei Ornamenten

Popups bleiben offen, während Gebäude platziert werden. Sie schließen sich bei Rechtsklick oder Klick auf die leere Benutzeroberfläche.

---

### Gebäudeinformationspanel

Sichtbar oben rechts auf der Benutzeroberfläche, wenn ein Gebäude ausgewählt oder in der Vorschau ist:

- Name, Kategorie, Icon, Kachelabmessungen, Rotation
- Anzahl betroffener Gebäude (für Effektradius-Gebäude, live aktualisiert beim Verschieben)
- Freie Kacheln im Einflussradius (Gebäude mit freien Kacheln im Radius)
- **Upgrade-Schaltfläche** - ersetzt das Gebäude direkt durch die nächste Stufe (Wohnhäuser, Monumente, Infrastruktur)
- **Modul bauen-Schaltfläche** - Wechselt in den Modulplatzierungsmodus für dieses Gebäude. Die Module werden dann dem ausgewählten Gebäude zugeordnet und auf dessen erforderliche Modulanzahl für die Basisproduktivität von 100 % angerechnet. Wenn zwei oder mehr Gebäude mit Modulen eine gemeinsame Grenze haben, ändern sich ihre Farben automatisch, sodass man besser erkennen kann, welche Module zu welchem Gebäude gehören.
- **Modullimit** - bedeckte Feldfläche / Limit (halbe Kacheln zählen 0,5, zusätzlich der abgerundete Wert, den das Spiel zeigt); rot bei Überschreitung. Eine Zeile *Cut off* erscheint, wenn Teile des Feldes nicht über Kanten mit der Farm verbunden sind. Die Checkbox *Ceres: +50% Farm Fields* erhöht das Limit von Farmen und Plantagen um 50 %.
- **Variante-Schaltfläche** (Farmen in Aegyptus) - wechselt zwischen normaler und Flussufer-Variante der Farm, samt ihrer Felder
- **Tech-Effekte-Schaltfläche** (wird angezeigt, sofern verfügbar) – öffnet ein Popup-Fenster mit einer Liste der verfügbaren Forschungs-Upgrades für dieses Gebäude. Hier können einzelne Effekte ein- oder ausgeschaltet werden; aktive Effekte werden sofort in der Radius-Einschlagskarte, der Anzahl der Ziele im Wirkungsbereich und den Bonussummen angezeigt.
- **Itemeffekte-Schaltfläche** (wird angezeigt, sofern verfügbar) – öffnet ein Popup-Fenster mit einer Liste der verfügbaren Item-Upgrades für dieses Gebäude. Hier können einzelne Effekte ein- oder ausgeschaltet werden; aktive Effekte werden sofort im Informationsfeld des Gebäudes und in den Gesamtwerten angezeigt. Itemeffekte sind copy/paste beständig.
- Aufschlüsselung der Bau- und Unterhaltskosten

---

### Layout-Infopanel

Immer in der rechten Seitenleiste sichtbar:

- Gebäudeanzahl pro Typ
- Summierte Bau- und Unterhaltskosten
- Summe der vom Layout generierte Attribute
- Begrenzungsrahmen-Abmessungen, kompakter Flächenbedarf, **Layout-Effizienz %**

Alle Werte werden live aktualisiert.

---

### Rückgängig / Wiederholen

| Kürzel | Aktion |
|--------|--------|
| Strg+Z | Rückgängig (bis zu 50 Schritte) |
| Strg+Y | Wiederholen |

Jede größere Aktion - Platzieren, Löschen, Verschieben, Straßentausch, Einfügen - erzeugt einen Rückgängig-Schritt. Mehrkachelige Ziehvorgänge werden als ein Schritt zusammengefasst.

---

### Speichern / Laden / Exportieren

| Kürzel | Aktion |
|--------|--------|
| Strg+N | Neues Layout |
| Strg+O | Layout öffnen |
| Strg+S | Speichern (Speichern unter, wenn noch kein Pfad festgelegt) |

**Format**: `.a117l` (JSON intern). Speichert GUID, Rasterposition, Rotation und Modul-Verknüpfungen jedes Gebäudes.

**PNG-Export** (Datei → *Als PNG exportieren…*):
- Optionale Checkbox fügt das Statistik-Panel rechts neben der Benutzeroberfläche ein
- 90°-Raster mit fester Kachelgröße überlagert von den Gebäuden; Gebäudesymbole werden angezeigt

---

### Stempel

Das Tool liest und schreibt die **Stempel** des Spiels - Layouts wandern so in beide Richtungen zwischen Planer und Anno 117.

#### Stempel aus dem Spiel verwenden

Klicke auf die Schaltfläche **Stempel** neben *Ornamente* (oder auf den Eintrag *Stempel* unter *Infrastruktur*). Die Leiste zeigt deine Stempelordner und Stempel der aktiven Region aus `Dokumente\Anno 117 - Pax Romana\stamps`. Ein Klick auf einen Stempel hängt ihn als Vorschau an den Cursor - er lässt sich wie eine eingefügte Gruppe drehen und per Klick platzieren. Übernommen werden Gebäude, Straßen, Aquädukte, Wasserkanäle, Mauern mit Toren, Hecken und Farmfelder (inklusive halber und Viertelkacheln); Felder bleiben ihrer Farm zugeordnet.

*Reload stamps from the game folder* (in derselben Leiste) lädt Stempel nach, die im Spiel erstellt wurden, während das Tool lief.

#### Auswahl als Stempel speichern

Gebäude auf der Benutzeroberfläche auswählen und **Datei → Save Selection as Stamp…** wählen (oder *Save selection as stamp…* in der Stempel-Leiste). Name, Region, Ordner (vorhanden, neu oder keiner) und Icon festlegen. Die Felder ausgewählter Farmen werden automatisch mitgenommen.

Du kannst auch eine Insel aus einem deiner Spielstände importieren und alle Gebäude mit *Strg + A* auswählen, um anschließend die gesamte Insel als Stempel zu exportieren. Auf diese Weise kannst du deine Insellayouts zwischen verschiedenen Spielständen hin- und herkopieren. Hinweis: Die Performance des Spiels verschlechtert sich erheblich, wenn diese „Inselstempel“ im Spiel verwendet werden.

- **Anno 117 vor dem Speichern schließen.** Das Spiel überschreibt seinen Stempelordner, während es läuft; neue Stempel erscheinen nach dem nächsten Spielstart.
- Beim Speichern in einen vorhandenen Ordner wird der Stempel an dessen Datei angehängt; eine Sicherung der Originaldatei liegt in `%APPDATA%\Anno 117 Layout Tool\stamp_backups`.
- Das Tool warnt vor dem Speichern, wenn eine Farm mehr Feldfläche hat, als das Spiel erlaubt, oder Felder nicht kantenverbunden sind - das Spiel würde diese Kacheln beim Platzieren entfernen.

Der Export schreibt Stempel genau so wie das Spiel und passt einige Dinge an, die das Spiel sonst ablehnen würde:

- diagonale Netzteile und Tore werden auf Kachelmitten verschoben, Felddreiecke unter einer solchen Straße entfallen;
- Aquädukte, Kanäle, Mauern und Hecken knicken an einer Kachel nie um mehr als 90° ab - schärfere Kurven werden wie im Spiel über die benachbarte gerade Kachel geführt;
- Aquäduktbögen werden als erhöhte Aquädukte geschrieben.

Beim Platzieren eines Stempels im Spiel werden Wohnhäuser in ihrer ersten Stufe gebaut, ausgebaute Gebäude (z. B. *Geräumiger Kornspeicher*) in ihrer Grundversion, und Felder auf trockenem Boden wechseln zur *trockenen* Feldvariante - das ist normales Spielverhalten.

> Stempel benötigen **FileDBReader**, dasselbe Tool wie der Spielstand-Import (wird beim ersten Gebrauch automatisch heruntergeladen).

---

### Insel- & Spielstand-Import

Das Tool kann eine Anno-117-Insel als Planungshintergrund auf die Benutzeroberfläche legen und optional alle Gebäude, die im Spielstand bereits vorhanden sind, übernehmen.

#### Insel laden (Strg+I)

*Datei → Insel laden…* öffnet eine Auswahlliste aller im Tool enthaltenen Inseln. Nach der Auswahl wird die Inselgeländeform als farbige Hintergrundebene auf der Benutzeroberfläche eingeblendet. Externe Werkzeuge oder eine Spielinstallation sind dafür nicht erforderlich. Diese Option eignet sich, wenn man ein Layout auf einer bekannten Inselform von Grund auf neu planen möchte.

- Die Insel-Überlagerung bewegt sich und zoomt zusammen mit der Benutzeroberfläche.
- **Datei → Insel entfernen** löscht sie, ohne platzierte Gebäude zu beeinflussen.
- Die Insel wird als Teil der `.a117l`-Layoutdatei gespeichert und beim Laden wiederhergestellt.

#### Kachelfarben der Insel

Der Hintergrund nutzt verschiedene Farben, um anzuzeigen, wie die jeweilige Kachel genutzt werden kann:

| Farbe (Dunkel / Hell) | Kacheltyp | Bedeutung |
|-----------------------|-----------|-----------|
| Dunkles Marineblau / Sattblau | Meer | Offenes Meer - keine Bebauung möglich |
| Dunkelbraun / Sandstein | Gelände | Nicht bebaubares Terrain (Klippen, Berge, Flüsse) |
| Waldgrün / Grasgrün | Bebaubar | Normales bebaubares Land (trockenes Land auf Inseln in Aegyptus) |
| Tiefblau / Küstenblau | Hafen | Bebaubarer Küstenbereich (Hafen) |
| Olivgelb / Gelbgrün | Sumpf | Sumpffläche (bebaubar, Albion) |
| Dunkles Petrol / Petrol | Flussufer | Nilufer / Uferböschung (bebaubar, Aegyptus) |
| Sattgrün / Dunkelgrün | Fruchtbarer Boden | Natürlich fruchtbarer Boden (bebaubar, Aegyptus) |

Das Tool erzwingt diese Grenzen: Gebäude, die außerhalb von bebaubareren Kacheln platziert werden, erhalten eine rote Kollisionsfarbe und können nicht gesetzt werden.

#### Spielstand importieren (Strg+G)

*Datei → Spielstand importieren…* liest eine Anno-117-Speicherdatei (`.a8s`) ein und importiert sowohl die Inselgeländeform **als auch** alle dort bereits platzierten Gebäude direkt in die Benutzeroberfläche - praktisch, um eine bestehende Stadt zu dokumentieren oder rund um sie weiterzuplanen.

**Voraussetzungen:** Für den Import werden zwei kleine Programme der Anno Community benötigt, die die App beim ersten Aufruf automatisch zum Download anbietet:

- **RdaConsole** ([anno-mods/RdaConsole](https://github.com/anno-mods/RdaConsole)) - entpackt Dateien aus dem `.a8s`-Archiv
- **FileDBReader** - dekodiert die binären Inseldaten

Auf dem Rechner muss **.NET 6 oder neuer** installiert sein. Werden die Tools beim ersten Start nicht gefunden, öffnet sich ein Einrichtungsdialog; ein Klick auf **Download** lädt sie automatisch von GitHub herunter und installiert sie.

**Ablauf:**

1. **Strg+G** drücken oder *Datei → Spielstand importieren…* aufrufen.
2. Falls die Tools fehlen, den einmaligen Einrichtungsdialog abschließen.
3. Die Anno-117-Speicherdatei auswählen (Standardpfad: `Dokumente\Anno 117 - Pax Romana\accounts\<Konto-ID>\`). Speicherdateien haben die Endung `.a8s`.
4. Ein Fortschrittsdialog lädt den Spielstand im Hintergrund und listet alle spielereigenen Inseln auf.
5. Die gewünschte Insel auswählen und auf **Import to Canvas** klicken.

Nach einem Import lässt sich über *Datei → Spielstand-Insel wechseln…* ohne erneute Dateiauswahl zu einer anderen Insel desselben Spielstands wechseln. Oben links auf der Benutzeroberfläche wird angezeigt, welche Insel geladen ist und ob sie aus der Inselauswahl oder einem Spielstand stammt.

Alle drei Regionen werden unterstützt, auch **Aegyptus**: Seine Inseln sind Teile einer großen Tal-Karte, deren Bereiche sich überlappen; das Tool ordnet jede Stadt dem Inselteil zu, dessen spielbares Gebiet sie enthält. Aquäduktbögen, Wasserkanäle, Mauern mit Toren, Brücken und Farmfelder (inklusive *trockener* Feldvarianten und halber/Viertelkacheln auf 45°-Feldern) werden importiert.

> **Hinweis:** Gebäude im Blaupausenzustand (noch nicht fertig gebaut) werden beim Import ausgelassen.

---

### Einstellungen & Lokalisierung

- **12 Sprachen**: English, Deutsch, Français, Español, Italiano, Polski, Русский, Português (BR), 日本語, 한국어, 简体中文, 繁體中文
- Sprachauswahl beim ersten Start; Änderung jederzeit über Einstellungen → *Sprache ändern…*
- Auch die eigenen Texte des Tools (Menüs, Dialoge, Planer und Meldungen) gibt es in allen 12 Sprachen; Gebäude-, Item- und Effektnamen stammen aus dem Spiel. Nach einem Sprachwechsel wechseln die Menüs sofort; für alle übrigen Texte das Tool neu starten.
- Individuelle Farbanpassungen pro Gebäude und Kategorie; Zurücksetzen über Einstellungen → *Gebäudefarben zurücksetzen…*
- Alle Einstellungen werden in `%APPDATA%\Anno 117 Layout Tool\settings.json` gespeichert

---

## Tastaturkürzel-Übersicht

| Kürzel | Aktion |
|--------|--------|
| Strg+N | Neues Layout |
| Strg+O | Layout öffnen |
| Strg+S | Speichern |
| Strg+G | Spielstand importieren |
| Strg+I | Insel laden |
| Strg+Z | Rückgängig |
| Strg+Y | Wiederholen |
| Strg+A | Alle auswählen |
| Strg+C | Ausgewählte kopieren |
| Strg+V | Einfügen |
| M | Verschiebemodus |
| Entf | Ausgewählte löschen / Baumodus beenden |
| Esc | Baumodus beenden / Abbrechen |
| `.` | 45° im Uhrzeigersinn (mit Straßen: 90°) |
| `,` | 45° gegen den Uhrzeigersinn (mit Straßen: 90°) |
| Shift+U | Straßentausch (wenn eine Straßenkachel ausgewählt ist) |
| Pos1 | Layout in Ansicht einpassen |
| Mittlere Maustaste (kein Ziehen) | 45°-Drehung |
| Mittlere Maustaste + Ziehen | Benutzeroberfläche schwenken |
| Mausrad | Zoomen |
| Shift+Mausrad (über Menüleiste) | Horizontal scrollen |

---

## Bekannte Probleme

**Rotation mit Straßen oder 1×1-Feldern in der Auswahl ist auf 90°-Schritte begrenzt.**
Das Rotieren einer gemischten Gruppe aus Wohngebäuden und Straßenkacheln in 45°-Schritten würde die 90°/45°-Gitterfamiliengrenze überschreiten, was die Straßengeometrie nicht korrekt auflösen kann, und 1×1-Farmfelder müssen im 90°-Raster bleiben. Das Tool wandelt den Tastendruck automatisch in einen 90°-Schritt um, wenn Straßenkacheln oder Felder in der Auswahl vorhanden sind. Andere Auswahlen rotieren weiterhin in 45°-Schritten.

**Mit älteren Versionen erstellte Layouts können 45°-Farmfelder oder diagonale Straßen auf Kachelecken enthalten.**
45°-Feldkacheln werden vom Spiel abgeschnitten, wenn das Layout als Stempel verwendet wird - ersetze sie durch 90°-Felder. Diagonale Straßen auf Kachelecken werden beim Speichern eines Stempels automatisch auf Kachelmitten verschoben; zeichne sie neu, um genau zu sehen, was das Spiel baut.

**Gruppenverschieben kann sich in der Nähe von Hindernissen unresponsiv anfühlen.**
Beim Ziehen mehrerer Gebäude bewegt sich die gesamte Gruppe nur, wenn alle Gebäude an der neuen Position kollisionsfrei platziert werden können. Blockiert ein Gebäude am Rand der Gruppe, bleibt die gesamte Gruppe stehen. In diesem Fall das blockierende Gebäude aus der Auswahl entfernen und den Rest separat verschieben.

**Straßenreichweite ist in dichten 45°-Straßennetzen näherungsweise.**
Der BFS-Graph basiert auf Polygon-Adjacency-Tests; in sehr dichten Straßennetzen kann die ermittelte Hop-Anzahl um ±1 vom Spielwert abweichen.

**Schwenken und Zoomen können sich bei sehr großen, aus Spielständen importierten Inseln langsamer anfühlen.**
Das Importieren einer voll ausgebauten Insel aus einem Spielstand im späten Spielverlauf kann 5.000–10.000 oder mehr platzierte Gebäude auf die Benutzeroberfläche laden. Die Benutzeroberfläche zeichnet derzeit jedes platzierte Gebäude neu, unabhängig davon, was tatsächlich sichtbar ist, weshalb sich Schwenken und Zoomen bei einem sehr großen Layout weniger flüssig anfühlen kann als bei einem manuell erstellten, kleineren Layout. Das Platzieren einzelner Gebäude und Straßen ist davon nicht betroffen und bleibt unabhängig von der Stadtgröße schnell. Alle Daten bleiben erhalten und alle Funktionen sind weiterhin nutzbar.

**Produktionsketten-Popups zeigen nur Basis-Spieldaten.**
Modifizierte oder gemoddete Produktionsketten werden nicht angezeigt.

### Lizenz:
MIT

### Credits:
- DuxVitae für seine großartige Arbeit am Anno 117 [Asset Extractor](https://github.com/anno-mods/asset-extractor), mit dessen Hilfe ich die Skripte erstellt habe, um alle für dieses Projekt erforderlichen Daten zu extrahieren
- Oliver Saggau für seine ausführliche Dokumentation sowohl zu den [Savegames](https://github.com/oliversaggau/anno-designer/blob/Savegames/AnnoDesigner.Import/docs/Anno117_Savegames.md) als auch zu den [Insel-Dateien](https://github.com/oliversaggau/anno-designer/blob/Savegames/IslandOutlinesExtractor/README.md) in seinem Branch des aktualisierten Anno Designers. Sie haben enorm dabei geholfen, diese Funktionen in meiner App zu implementieren.
- Claude-Code zur Umsetzung meiner Vision eines Layout-Tools für Anno 117

---

*Bei Fragen, Fehlermeldungen und Beiträgen eröffnet bitte ein Issue oder einen Pull Request auf dem [GitHub repository](https://github.com/taludas/anno-117-layout-tool).*