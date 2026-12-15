// Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
//
// This file is part of the gaeco platform system.
//
// Use of this file is governed by the terms of the license
// in LICENSE.md at the root of this repository.
// Unauthorized copying, modification, distribution, or use of this file,
// via any medium, is strictly prohibited except as expressly permitted
// under that license.

import {
  Alert,
  Button,
  CircularProgress,
  Dialog,
  DialogContent,
  DialogTitle,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableRow,
  Typography,
} from "@mui/material";
import { useEffect, useState } from "react";
import { downloadImportFile, type ImportSource } from "../api/importsApi";
import { notify } from "../features/progress/progressBoard";
import { usePlugin, type FileRef } from "../plugin";

/** The class of the file reference node every upload delivers. */
const FILE_RESOURCE_CLASS = "https://gaeco.ekkodale.com/ontology/mont#IfcFileResource";

interface PublishedModelsProps {
  /** The models published against the selected building. */
  sources: ImportSource[];
  /** Whether the list is being loaded. */
  isLoading: boolean;
  /** Why the list could not be loaded, if it could not. */
  error: string | null;
  /** Whether a publish is in flight, which disables the actions. */
  isBusy: boolean;
  /** The upload the form is currently set to replace, if any. */
  replaceTargetId?: string;
  /** Puts the upload form into replace mode for this model. */
  onReplace: (source: ImportSource) => void;
  /** Removes the model and withdraws everything it delivered. */
  onRemove: (source: ImportSource) => void;
}

/**
 * The IFC models already published against the selected building.
 *
 * A published model is a thing here, not a one-off action: it has an ID, and
 * publishing a new file for it replaces what it delivered rather than adding a
 * second copy of every element to the graph. That is what lets an architecture
 * model and a structural model sit on the same building without either being
 * mistaken for a version of the other - so the list has to exist for the user to
 * address them at all.
 */
const PublishedModels = ({
  sources,
  isLoading,
  error,
  isBusy,
  replaceTargetId,
  onReplace,
  onRemove,
}: PublishedModelsProps) => {
  // Removing withdraws data from the graph and cannot be undone, so it takes a
  // second press. A dialog would be the other way to do it; this keeps the
  // confirmation on the row that is about to disappear.
  const [pendingRemoval, setPendingRemoval] = useState<string | null>(null);
  const { select, selection, FileViewer } = usePlugin();
  const [shown, setShown] = useState<FileRef | null>(null);
  const [loadingFile, setLoadingFile] = useState<string | null>(null);

  // The blob URL lives as long as the dialog shows it.
  useEffect(() => {
    if (!shown) return;
    return () => URL.revokeObjectURL(shown.url);
  }, [shown]);

  const showFile = async (source: ImportSource) => {
    setLoadingFile(source.id);
    try {
      const blob = await downloadImportFile(source.id);
      setShown({
        url: URL.createObjectURL(blob),
        format: "ifc",
        mimeType: "application/x-step",
        title: source.file_name,
      });
    } catch (error) {
      notify({
        severity: "error",
        title: `${source.file_name}: ${error instanceof Error ? error.message : "Laden fehlgeschlagen"}`,
      });
    } finally {
      setLoadingFile(null);
    }
  };

  if (isLoading) {
    return (
      <Stack direction="row" spacing={1} className="mt-3" sx={{
        alignItems: "center"
      }}>
        <CircularProgress size={16} />
        <Typography variant="body2" color="textSecondary">
          Modelle werden geladen...
        </Typography>
      </Stack>
    );
  }

  if (error) {
    return (
      <Alert severity="warning" className="mt-3">
        {error}
      </Alert>
    );
  }

  if (sources.length === 0) {
    return (
      <Typography variant="body2" color="textSecondary" className="mt-3">
        Für dieses Gebäude wurde noch kein Modell freigegeben.
      </Typography>
    );
  }

  return (
    <>
      <Typography variant="body2" color="textSecondary" className="mt-2 mb-2">
        Ersetzen vergleicht das neue Modell mit dem, was diese Datei zuletzt geliefert hat,
        und entfernt die Differenz aus dem Graph. Entfernen löscht alles, was sie geliefert hat.
      </Typography>

      <TableContainer>
        <Table>
          <TableBody>
            {sources.map((source) => (
              <TableRow key={source.id}>
                <TableCell>
                  <div className="font-medium">{source.file_name}</div>
                  <div className="text-xs text-gray-400">{publishedAt(source)}</div>
                </TableCell>
                <TableCell align="right">
                  <Stack direction="row" spacing={1} sx={{
                    justifyContent: "flex-end"
                  }}>
                    {source.file_node_id && (
                      <Button
                        size="small"
                        variant={selection?.nodeId === source.file_node_id ? "contained" : "outlined"}
                        onClick={() =>
                          select(
                            { nodeId: source.file_node_id!, classification: FILE_RESOURCE_CLASS, useCaseId: source.use_case_id },
                            { showViewers: true },
                          )
                        }
                      >
                        Auswählen
                      </Button>
                    )}

                    {FileViewer && (
                      <Button
                        size="small"
                        variant="outlined"
                        disabled={loadingFile === source.id}
                        onClick={() => void showFile(source)}
                      >
                        Ansehen
                      </Button>
                    )}

                    <Button
                      size="small"
                      onClick={() => onReplace(source)}
                      disabled={isBusy}
                      variant={replaceTargetId === source.id ? "contained" : "outlined"}
                    >
                      Ersetzen
                    </Button>

                    <Button
                      size="small"
                      color="error"
                      disabled={isBusy}
                      onClick={() => {
                        if (pendingRemoval === source.id) {
                          setPendingRemoval(null);
                          onRemove(source);
                          return;
                        }

                        setPendingRemoval(source.id);
                      }}
                    >
                      {pendingRemoval === source.id ? "Wirklich entfernen" : "Entfernen"}
                    </Button>
                  </Stack>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>

      {FileViewer && (
        <Dialog open={shown !== null} onClose={() => setShown(null)} fullWidth maxWidth="lg">
          <DialogTitle>{shown?.title}</DialogTitle>
          <DialogContent sx={{ height: "75vh" }}>{shown && <FileViewer file={shown} />}</DialogContent>
        </Dialog>
      )}
    </>
  );
};

/**
 * The line under the file name. A surprising model is almost always an old one,
 * so when it was last published is the thing worth showing.
 */
const publishedAt = (source: ImportSource) => {
  if (!source.updated_at) return "Freigabezeitpunkt unbekannt";

  const published = new Date(source.updated_at);

  return Number.isNaN(published.valueOf())
    ? "Freigabezeitpunkt unbekannt"
    : `Zuletzt freigegeben: ${published.toLocaleString()}`;
};

export default PublishedModels;
