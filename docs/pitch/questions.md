# Fragen und kurze Antworten

Die Fragen, die wir zum Pitch und in den mündlichen Verteidigungen erwarten,
mit kurzen Antworten auf Deutsch. Sie beschreiben das Repository, nicht nur den
Pitch vom 1. Oktober: Zahlen und Quellen sind die der Pipeline, wie sie heute
läuft.

**"Warum speichert ihr die Rohdaten überhaupt?"**
Weil die Quellen nur den heutigen Stand liefern. Prognosen und Quoten werden
überschrieben, Anstosszeiten ändern sich. Unser Rohbereich ist das einzige
Archiv, das wir besitzen - und die Grundlage, um alles neu zu rechnen, ohne die
Quelle erneut zu fragen.

**"Was passiert, wenn ihr die Pipeline zweimal am selben Tag laufen lasst?"**
Nichts Schlimmes. Der Schlüssel ist Quelle, Frage und Tag. Der zweite Lauf
überschreibt dieselbe Zeile. Wir melden sogar, ob sich die Antwort überhaupt
geändert hat.

**"Was passiert, wenn eine Quelle ausfällt?"**
Wir unterscheiden zwei Fehlerarten. Zu viele Anfragen, Serverfehler und
Netzprobleme werden wiederholt, mit wachsendem Abstand. Ein gesperrter Zugriff
oder ein fehlender Schlüssel wird sofort gemeldet, weil ein zweiter Versuch
nichts ändert. Der Lauf wird als fehlgeschlagen protokolliert, die alten Daten
bleiben unangetastet.

**"Warum keine Echtzeit?"**
Der Anwendungsfall ist eine Vorhersage vor dem Anpfiff. Ein Lauf pro Tag reicht,
und die Gratis-Limits erlauben ohnehin nicht mehr. Nur die Quoten holen wir kurz
vor dem Anpfiff häufiger, weil sie sich dann bewegen.

**"Wie verhindert ihr Data Leakage?"**
Durch die Konstruktion. Die Form eines Teams für ein Spiel benutzt nur Spiele,
die **vor** diesem Anpfiff fertig waren. Beim Wetter zählt nur eine Prognose,
die vor dem Anpfiff geholt wurde. Beides steht so im SQL. Das Dashboard rechnet
diese Regeln zusätzlich aus den Tabellen nach, statt sie nur zu behaupten.

**"Warum holt ihr alte Saisons - reicht die laufende nicht?"**
Nein. Die laufende Ligaphase hat 144 Spiele, und erst wenige davon sind
gespielt. Ein Modell braucht Beispiele mit bekanntem Ausgang. Eine fertige
Saison kostet zwei Anfragen, ändert sich nie mehr und bringt 125 bis 189 Spiele.
Welche Saisons wir laden, steht in einer Einstellung - eine Zeile ändern, fertig.

**"Sind alte Saisons überhaupt vergleichbar?"**
Teilweise. 2024/25 wurde das Format geändert. Wir speichern darum zu jedem Spiel
die Saison, damit ein Modell die Formate unterscheiden kann. Wir werfen nichts
weg und tun auch nicht so, als wäre alles gleich.

**"Warum PostgreSQL und nicht direkt die Cloud?"**
Lokal entwickeln ist schneller und kostenlos, und das Modul verlangt PostgreSQL
lokal. Der Aufbau - roh, sauber, fertig - ist derselbe wie später in BigQuery.
Der Umzug ist darum ein Wechsel des Ziels, kein Neubau.

**"Warum vier Anbieter und nicht einer?"**
Weil die Fussball-Schnittstelle kein Wetter, keine Koordinaten und keine echten
Quoten liefert. Jede Quelle schliesst genau eine Lücke, und jede ist gratis.

**"Wie viele Daten sind das?"**
Pro Tag unter zwei Megabyte. Eine Saison ist eine Anfrage von etwa 200 Kilobyte.
Die Tiefe kommt aus der Geschichte: 47 Saisons sind gelistet, der Gratis-Tarif
liefert aber nur ab 2023/24 (gemessen am 2. Dezember, ADR-008). Mit acht
Wettbewerben und drei alten Saisons sind es 10'103 Spiele.

**"Was ist noch offen?"**
Stand Final: der Lauf im echten Google-Cloud-Projekt mit seinen Belegen (das
Runbook ist bereit), der Test auf dem Rechner des zweiten Studenten und der Tag
`final`. Die Tabelle pro Spiel und Tag, der Cloud-Weg mit Terraform und die
Zahl der Saisons sind erledigt. Das steht im Backlog.

**"Warum ladet ihr jeden Tag alles neu statt nur die Änderungen?"**
Weil die Antwort klein und begrenzt ist: eine Anfrage, 212 Kilobyte, das ganze
Turnier. Nur die Änderungen zu holen würde eine zusätzliche Anfrage kosten, um
überhaupt zu erfahren, *was* sich geändert hat - und es würde die Spiele
übersehen, die die Schnittstelle **dazufügt**, etwa nach der Auslosung im
Dezember. Ein Volllauf heilt sich ausserdem selbst: ein verpasster Tag ist am
nächsten Tag wieder ausgeglichen. Genau dort, wo inkrementell richtig ist,
machen wir es auch inkrementell: alte Saisons einmal, Wappen einmal pro Adresse,
Stadien einmal pro Verein. Die Regel ist also nicht "immer voll", sondern "voll,
solange die Antwort klein und veränderlich ist".

**"Was passiert bei hundertmal so vielen Daten?"**
Die Ingestion bleibt, wie sie ist - sie ist durch die Gratis-Limits begrenzt,
nicht durch unsere Technik: zehn Anfragen pro Minute heisst, hundert Saisons
brauchen rund zwanzig Minuten, einmalig. Der Engpass wandert in die
Transformation, denn die baut die Tabellen heute komplett neu. Bei hundertmal
mehr Daten würden wir pro Saison beziehungsweise pro Tag partitionieren und nur
die betroffene Partition neu rechnen; der Rohbereich hat den Tag schon als
Schlüssel, die Struktur dafür steht also. In BigQuery wäre es dieselbe Idee mit
Partitionierung nach Datum. Ehrlich gesagt: gemessen haben wir das nicht, wir
haben es hergeleitet - heute sind es 458 Spiele, das ist für PostgreSQL nichts.

**"Warum Dagster und nicht Airflow?"**
Wegen der Backfills und wegen der Grösse. Unser Denkmodell ist "ein Lauf pro
Tag", und genau das ist in Dagster eine Partition: einen Zeitraum nachzuholen
ist ein Knopf, keine selbstgeschriebene Schleife. Dazu kommt der Aufwand im
Container: Dagster sind zwei Dienste neben unserer bestehenden Datenbank,
Airflow wären mindestens vier plus Warteschlange. Airflow ist der Industrie-
Standard, das ist der Nachteil unserer Wahl - aber wir müssen es in zehn
Minuten erklären können, und Dagsters Assets sind eins zu eins unsere Tabellen.
Der Vergleich mit vier Werkzeugen steht in ADR-002.

**"Wie wisst ihr, ob die Daten stimmen?"**
Wir behaupten es nicht, wir prüfen es nach jedem Lauf: 31 Prüfungen lokal und
29 in BigQuery, deren Ergebnis in der Datenbank landet. Die kritischen (lokal 23,
in BigQuery 20) brechen den Lauf ab - zum Beispiel, wenn ein Formwert ein Spiel
benutzt, das nach dem Anpfiff lag. Die Warnungen bleiben sichtbar, etwa ein
Verein ohne Stadion. Wir haben das absichtlich nicht auf eine Folie genommen, weil es
Milestone 1 nicht verlangt - erklären können wir es.

**"Dürft ihr diese Daten überhaupt verwenden?"**
Ja, und wir haben es pro Quelle nachgelesen: Open-Meteo steht unter CC BY 4.0,
OpenStreetMap unter ODbL - beide verlangen Namensnennung, die im Repository
steht. Die Fussball-Schnittstelle und die Quoten nutzen wir im Gratis-Tarif für
Lern- und Evaluationszwecke, mit Schlüsseln, die nie im Repository liegen. Wir
scrapen nichts und wir veröffentlichen die Daten nicht weiter.

## Finale Verteidigung: der Cloud-Pfad

Ergänzt für den finalen Meilenstein. Die Entscheidungen dahinter stehen in
[ADR-007](../adr/ADR-007-cloud-lake-and-warehouse.md), die Entwicklung seit
v0.1 in [Architektur v1.0](../architecture/architecture-v1.0.md).

**"Wo landen die Daten in der Cloud, und warum genau so?"**
In einem Cloud-Storage-Bucket, ein Objekt pro Frage und Tag:
`raw/<tabelle>/ingestion_date=<tag>/<schlüssel>.json`. Der Name ist für dieselbe
Frage am selben Tag immer derselbe - das ist der gleiche Schlüssel wie der
UNIQUE-Schlüssel lokal. Ein zweiter Lauf überschreibt das Objekt, ein neuer Tag
legt ein neues an. Der Bucket ist versioniert: Ein überschriebenes Objekt bleibt
30 Tage erhalten.

**"Die Aufgabe verlangt, dass der Produktionspfad nicht lokal zwischenspeichert. Wie stellt ihr das sicher?"**
Die Antwort geht von der Quelle in den Speicher und direkt in den Bucket. Auch
die Planungsfragen - welche Spiele stehen an, wo ist das Stadion, wann haben wir
zuletzt Quoten geholt - beantwortet der Bucket, nicht PostgreSQL und nicht
BigQuery-Staging. Der Architekturtest `test_layering.py` prüft das für beide Pfade.

**"Was passiert, wenn ihr den Cloud-Lauf zweimal am selben Tag startet?"**
Gar nichts Neues. Die Objekte bekommen dieselben Namen, der Load ersetzt die
Tagespartition in einer Transaktion, und jede Transformationsdatei ersetzt genau
den Teil der Tabelle, der ihr gehört. Ein Integrationstest lässt den Tag zweimal
laufen und vergleicht alle Zeilenzahlen - auch über Dagster.

**"Warum Load Jobs und keine External Tables?"**
External Tables lesen den Bucket bei jeder Abfrage neu und können keinen Tag
ersetzen. Load Jobs sind gratis, und mit "landen, dann Partition tauschen" ist
das Nachladen eines Tages idempotent. Die ganze Rohzone lässt sich jederzeit aus
dem Bucket neu aufbauen: `python -m deng.cloud load --all`.

**"Warum kein MERGE?"**
Weil wir den aktuellen Stand ohnehin bei jedem Lauf vollständig neu berechnen:
Die Form hängt von allen früheren Spielen ab. Ein MERGE würde also jede Zeile
aktualisieren. Löschen und Einfügen des eigenen Tabellenteils in einer
Transaktion ist einfacher und beim Rerun leichter zu begründen.

**"Erklärt eure Partitionierung."**
Nach den Fragen, die an die Daten gestellt werden. Spiele nach Monat des
Spieldatums: Eine Saison sind etwa zehn Partitionen, Tagespartitionen hätten nur
eine Handvoll Zeilen. Prognose und Snapshot nach Tag, weil jeder Lauf genau seine
Partition schreibt und man "was wussten wir am Tag D" abfragt. Der Snapshot ist
zusätzlich nach `days_to_kickoff` geclustert, für "alle Spiele sieben Tage vor
Anpfiff". Kleine Tabellen partitionieren wir gar nicht.

**"Was ist der Grain von `fact_match_snapshot`, und warum ist das eure Trainingstabelle?"**
Eine Zeile pro Spiel, das zum Zeitpunkt des Laufs noch nicht angepfiffen war, pro
Lauftag. Ein Modell muss lernen mit dem, was N Tage vor dem Spiel bekannt war.
`WHERE days_to_kickoff = 7` ergibt genau diese Trainingsmenge; das Label kommt
später über die View `training_snapshot` dazu.

**"Wie verhindert der Snapshot Leakage, auch wenn ihr ihn neu aufbaut?"**
Jede Eingabe ist auf das begrenzt, was der Bucket am Ende des Lauftages hatte -
nie auf die heutigen Tabellen. Vier kritische Prüfungen rechnen das nach, unter
anderem: Keine Form zählt mehr Spiele, als bis zum Ende des Snapshot-Tages
gespielt waren.

**"Wo ist euer Service-Account-Key?"**
Es gibt keinen. Terraform legt das Service-Konto an, und wer die Pipeline
betreibt, übernimmt es per Impersonation mit kurzlebigen Tokens. Das Konto darf
nur Objekte in einem Bucket schreiben, Tabellen in vier Datasets ändern und Jobs
starten - sonst nichts.

**"Was macht Terraform, und was bewusst nicht?"**
Bucket, vier Datasets, Service-Konto und die Rechte. Die Tabellen nicht: Die
legt `make cloud-init` aus den SQL-Dateien an, die sich mit dem Code ändern. Die
Infrastruktur ändert sich selten, das Schema mit jeder Transformation.

**"Wie testet ihr die Cloud ohne Google-Konto - und was beweist das nicht?"**
Mit Emulatoren für Cloud Storage und BigQuery in Docker Compose; CI lässt den
ganzen Pfad darauf laufen und vergleicht das BigQuery-Ergebnis mit dem aus
PostgreSQL. Der Emulator ist aber nicht BigQuery: Rechte, Regionen,
Partition-Pruning und Kosten prüft er nicht. Dafür ist das Runbook für unser
echtes Projekt da.

**"Was passiert, wenn BigQuery mitten in der Transformation ausfällt?"**
Jede Kette ist eine Transaktion. BigQuery rollt sie zurück, das alte Produkt
bleibt stehen. Vorübergehende Fehler wiederholt Dagster nach 1, 2 und 4
Minuten; ein Syntax- oder Rechtefehler bricht sofort ab, weil eine Wiederholung
nichts ändert.

**"Was kostet das?"**
Im Gratis-Kontingent, geschätzt aus den gemessenen Antwortgrössen: unter 1 GB
Rohdaten pro Saison und Wettbewerb, ein Lauf liest die Rohzone einmal - mit acht
Ligen nach einer Saison einige zehn GB im Monat, weit unter 1 TB. Load Jobs sind
gratis. Die echten Bytes misst das Runbook.

**"Und bei hundertmal so vielen Daten?"**
Dann wird der tägliche Neuaufbau teuer, weil er die ganze Rohzone liest. Der
nächste Schritt wäre, nur die neueste Antwort pro Frage zu lesen oder Staging
inkrementell pro Partition zu bauen. Die Ablage im Bucket und die Partitionen
müssten nicht ändern.

**"Warum läuft der Cloud-Job um 06:30 und nicht um 06:00?"**
Weil beide Jobs dieselbe Fussball-Schnittstelle fragen, und ihr Limit von zehn
Anfragen pro Minute gilt pro Konto, nicht pro Job.

**"Was würdet ihr als Nächstes ändern?"**
Den Orchestrator selbst in die Cloud bringen, etwa als Cloud-Run-Job mit
Cloud Scheduler - am Code ändert das nichts. Dann eine Benachrichtigung bei
einem fehlgeschlagenen Lauf und das breite Multi-Liga-Exportprodukt nach
BigQuery portieren.

## Finale Verteidigung: Saisons, Betrieb, Belege

Ergänzt am 2. Dezember 2026. Die Zahlen stammen aus
[ADR-008](../adr/ADR-008-training-seasons.md) und dem
[Clean-Environment-Test](../evidence/clean-environment-test.md#final-milestone-clean-environment-test-2-december-2026).

**"Wie viele alte Saisons bekommt das Modell, und warum genau so viele?"**
Drei: 2023, 2024 und 2025, also jede fertige Saison, die der Gratis-Tarif
liefert. Ab 2022 antwortet die Schnittstelle mit 403, für alle acht
Wettbewerbe. Gemessen, nicht geraten: dasselbe Basismodell, einmal mit einer und
einmal mit zwei Trainingssaisons, getestet auf denselben 2'552 Spielen von
2025/26. Mit zwei Saisons sinkt der Log-Loss von 1.0450 auf 1.0309, und das
95-%-Intervall des Unterschieds liegt ganz über null.

**"Und eine dritte Trainingssaison - bringt die noch etwas?"**
Das können wir heute nicht messen, und das sagen wir auch so. Dafür bräuchten
wir eine fertige Testsaison nach 2025/26, also 2026/27 im Juni 2027. Das Skript
dafür liegt bereit. Bis dahin spricht nichts dagegen: Die älteste Saison kostet
16 Anfragen, einmalig, und liefert die Vorgeschichte für die Formwerte der
nächsten.

**"Warum ist ein Modell mit nur 2023/24 schlechter als raten?"**
Weil die älteste Saison ohne Vorgeschichte startet: nur 71 % ihrer Spiele haben
für beide Teams zehn frühere Spiele, später über 90 %. Beim Brier-Score ist es
noch besser als die Klassenverteilung, beim Log-Loss nicht, weil es bei einigen
Spielen zu sicher ist. Darum ist die älteste Saison vor allem Aufwärmphase für
die Features.

**"Was, wenn der Gratis-Zeitraum nächstes Jahr weiterwandert?"**
Dann fehlt 2023 bei einem neuen Abruf, nicht bei uns. Eine fertige Saison holen
wir genau einmal und behalten sie in der Rohzone. Gerade deshalb holen wir sie
jetzt.

**"Hat jemand das Projekt ausserhalb eures eigenen Rechners aufgesetzt?"**
Ja, zweimal in einem frischen Container, nur mit dem README: am 18. Oktober für
die Midterm-Abgabe, am 2. Dezember für das Final, lokal und mit dem Cloud-Pfad
auf den Emulatoren. Der zweite Test fand drei Fehler. Der Probelauf ohne
API-Schlüssel scheiterte in Dagster, weil die Beispieldaten nur die Champions
League enthalten, die Vorlage aber acht Wettbewerbe einstellt. Dasselbe galt
für die Cloud-Demo mit Dagster. Und der BigQuery-Emulator wurde nach zwei
Testläufen so langsam, dass der dritte scheiterte. Zwei sind im Code behoben,
einer im README. Offen ist noch der Test auf dem Rechner des zweiten Studenten.

**"Was macht Dagster, wenn ein Lauf scheitert?"**
Es kommt auf den Fehler an. Ein vorübergehender Fehler (429, 5xx, Netz,
Datenbank nicht erreichbar) wird wiederholt, nach 1, 2 und 4 Minuten. Ein
dauerhafter Fehler (403, fehlender Schlüssel, eine kritische Datenprüfung)
bricht sofort ab, weil eine Wiederholung nichts ändert. Die nachgelagerten
Assets laufen dann gar nicht erst: Ohne Rohdaten keine Transformation. Der
Fehler steht mit Meldung in `meta.pipeline_runs`. Es läuft immer nur ein Lauf
gleichzeitig, damit zwei Tage sich nicht die Rohzone teilen. Repariert wird mit
demselben Knopf: die Partition neu materialisieren - das ist idempotent.

**"Zeigt uns einen Beleg, nicht eine Beschreibung."**
Im Ordner `docs/evidence/` steht zu jeder Behauptung die Konsolenausgabe des
Befehls aus dem README. Rerun ohne Duplikate: `local-pipeline-run.md` §2 und
der Cloud-Rerun in `cloud-pipeline-run.md`. Backfill: dieselben Dateien, über
die CLI und über Dagster. Der frische Aufbau: `clean-environment-test.md`.
Die Saisons: `season-learning-curve-2026-12-02.md`. Jede Zahl lässt sich mit
dem Befehl daneben wiederholen.

**"Sind die Quoten im Dashboard echt?"**
Mit den mitgelieferten Beispielen nicht: Die Preise sind erfunden, und die Seite
sagt das. Mit einem Schlüssel ja: Der erste echte Abruf am 15. Oktober brachte
143 Events aus acht Wettbewerben. Alle wurden einem Spiel zugeordnet, nach
einem neuen Alias für Rennes, und danach waren noch 492 von 500 Credits übrig.
Historische Quoten gibt es nur im bezahlten Tarif, darum beginnt unsere
Geschichte mit dem ersten Abruf.
