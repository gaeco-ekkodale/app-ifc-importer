// Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
//
// This file is part of the gaeco platform system.
//
// Use of this file is governed by the terms of the license
// in LICENSE.md at the root of this repository.
// Unauthorized copying, modification, distribution, or use of this file,
// via any medium, is strictly prohibited except as expressly permitted
// under that license.

import type { TourPanel } from "./Tour";

/** Stable key for this module's tour, used for the storage key. */
export const TOUR_KEY = "ifc-uploader";

/** Shown in the panel header. */
export const MODULE_NAME = "IFC Upload";

/**
 * The steps that used to stand in the sidebar as a static Stepper.
 *
 * Moved into the tour because they are read once and then never again, while the
 * space they took is needed for the context selection - and because a panel that
 * sits beside the interface can be followed while clicking through it, which a
 * list in the corner cannot.
 */
export const TOUR_PANELS: TourPanel[] = [
  {
    title: "Gebäude wählen",
    body:
      "Links wählen Sie das Gebäude, zu dem das Modell gehört. Jedes Modell hängt an genau " +
      "einem Gebäude - die Auswahl entscheidet, woran es im Graph angebunden wird.",
  },
  {
    title: "Gewerk wählen",
    body:
      "Die Reiter oben trennen Architektur, Statik und Haustechnik. Sie entscheiden, gegen " +
      "welche IDS geprüft wird und unter welchem Reiter das Modell danach erscheint. Eine " +
      "Datei ist nur dort zu sehen, wo sie hochgeladen wurde.",
  },
  {
    title: "Modell hochladen",
    body:
      "Ziehen Sie die IFC-Datei in das Feld. Sie wird sofort gegen die hinterlegten " +
      "Information Delivery Specifications geprüft; das Ergebnis steht unter der Datei.",
  },
  {
    title: "Freigeben",
    body:
      "Nach erfolgreicher Prüfung reichen Sie das Modell über „Freigeben“ ein. Erst dann " +
      "gehen seine Elemente in den Graph.",
  },
  {
    title: "Ersetzen und Entfernen",
    body:
      "Ein freigegebenes Modell bleibt adressierbar. „Ersetzen“ vergleicht die neue Datei mit " +
      "der letzten und entfernt die Differenz aus dem Graph; „Entfernen“ nimmt alles zurück, " +
      "was das Modell geliefert hat. Beides braucht keine neue Auswahl.",
  },
];
