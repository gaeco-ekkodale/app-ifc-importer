# Replace and remove

Each released model stays addressable in the list:

- `Auswählen` selects the model's file reference, so viewers in the viewer bar (e.g. an IFC viewer)
  show it; `Ansehen` opens the file in the host's file viewer.
- `Ersetzen` marks the model; the next model you release replaces it. The new file is compared with
  what the model delivered last, and the difference is removed from the graph. The new file may have
  another name.
- `Entfernen`, confirmed with `Wirklich entfernen`, withdraws everything the model delivered and
  removes its file. An element another released model also delivers stays.

Whether the platform applied a release, and any conflicts with values set elsewhere, is shown in the
Event Router plugin.
