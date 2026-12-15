// Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
//
// This file is part of the gaeco platform system.
//
// Use of this file is governed by the terms of the license
// in LICENSE.md at the root of this repository.
// Unauthorized copying, modification, distribution, or use of this file,
// via any medium, is strictly prohibited except as expressly permitted
// under that license.

import { Download, UploadFile } from "@mui/icons-material";
import {
  Typography,
  Paper,
  IconButton,
  Button,
  Divider,
  ListItem,
  ListItemIcon,
  Tab,
  Tabs,
  Alert,
} from "@mui/material";
import { ReactElement, useEffect, useState, useRef } from "react";
import { useDropzone } from "react-dropzone";
import { Delete as DeleteIcon } from "@mui/icons-material";
import UploadFileIcon from "@mui/icons-material/UploadFile";
import { useAuth } from "react-oidc-context";
import {
  ApiError,
  DefaultService,
  FileUploadResponse,
  Project,
} from "../api";
import { publishFile, uploadFile, type ImportSource } from "../api/importsApi";
import Tour from "../features/tour/Tour";
import { notify } from "../features/progress/progressBoard";
import { MODULE_NAME, TOUR_KEY, TOUR_PANELS } from "../features/tour/tourContent";
import { useImportSources } from "../hooks/useImportSources";
import PublishedModels from "./PublishedModels";
import { MessageComponent } from "./MessageComponent";
import { useQueryClient } from "@tanstack/react-query";
import ProjectSelect from "./ProjectSelect";

type MetaFile = {
  file: File;
  steps: ReactElement[];
  valid: boolean | null;
};

const MainPage = () => {
  const TabsTexts = ["Architektur", "Statik", "Haustechnik"];
  const [activeTab, setActiveTab] = useState(0);

  // The discipline everything on this page is scoped to. It decides which IDS the
  // upload is checked against, which models are listed, and - because it is part
  // of what identifies an upload - whether publishing a file replaces an existing
  // model or starts a new one.
  const trade = TabsTexts[activeTab];

  const [metaFile, setMetaFile] = useState<MetaFile>();
  const [uploadResponse, setUploadResponse] = useState<FileUploadResponse>();

  const [project, setProject] = useState<Project | null>(null);

  // The model the next publish replaces, if the user picked one. Null means the
  // upload starts a new model rather than a new version of an existing one.
  const [replaceTarget, setReplaceTarget] = useState<ImportSource | null>(null);
  const [publishing, setPublishing] = useState(false);

  const publishedModels = useImportSources(project, trade);

  const [requestFinished, setRequestFinished] = useState(false);

  // Bumped whenever the upload is discarded, so an upload still in flight can
  // tell on return that its result no longer belongs on screen.
  const uploadGeneration = useRef(0);

  // An upload is validated against, and stored for, the building and the trade
  // it was dropped under. Once either changes it must not stay publishable -
  // it would land on a building or under a tab the user is no longer looking
  // at - and neither may a replace target picked from the old list.
  const resetUpload = () => {
    uploadGeneration.current += 1;
    setMetaFile(undefined);
    setUploadResponse(undefined);
    setRequestFinished(false);
    setReplaceTarget(null);
  };

  const selectProject = (next: Project | null) => {
    resetUpload();
    setProject(next);
  };
  const client_id =
    localStorage.getItem("client_id") ?? new Date().getTime().toString();

  const auth = useAuth();
  const accessToken = auth.user?.access_token ?? "";
  const socketRef = useRef<WebSocket | null>(null);

  // Declared before the socket effect below, whose message handler calls it.
  const updateStep = (index: number, message: string, status: string) => {
    setMetaFile((prev) => {
      if (!prev) return prev;
      const updatedSteps = [...prev.steps];
      updatedSteps[index] = (
        <MessageComponent message={message} status={status} />
      );
      return { ...prev, steps: updatedSteps };
    });
    if (status === "error" || status === "success") {
      setMetaFile((prev) => {
        if (prev) {
          return {
            ...prev,
            valid:
              status === "success" &&
              (prev.valid === null || prev.valid === true),
          };
        }
        return prev;
      });
    }
  };

  // WebSocket connection setup with proper cleanup on unmount
  useEffect(() => {
    // Send token via Sec-WebSocket-Protocol (protocols) rather than in the URL.
    // The subprotocol must be a token without spaces; send raw token only.
    const socketProtocols = accessToken ? [accessToken] : undefined;
    const socket = new WebSocket(
      `${import.meta.env.VITE_SERVER_SOCKET_URL}/ws/${client_id}`,
      socketProtocols
    );

    socket.onmessage = (event) => {
      const data = JSON.parse(event.data);
      console.log(data);
      updateStep(data.step, data.message, data.status);
    };

    socketRef.current = socket;

    // Cleanup function: close connection on unmount
    return () => {
      if (socketRef.current && socketRef.current.readyState === WebSocket.OPEN) {
        socketRef.current.close();
        console.log("WebSocket connection closed on unmount");
      }
    };
  }, [client_id, accessToken]);

  const onDropFile = async (acceptedFiles: File[]) => {
    if(!project) {
      console.error("No project selected");
      return;
    }
    const generation = uploadGeneration.current;
    try {
      updateStep(0, "Datei wird hochgeladen", "loading");
      setRequestFinished(false);
      setMetaFile({
        file: acceptedFiles[0],
        steps: [<></>, <></>],
        valid: null,
      });

      const uploadResponse = await uploadFile(
        project.project_code,
        client_id,
        {
          file: acceptedFiles[0],
        },
        [trade], // Trades filter for IDS
        project.use_case_id,
        project.building_node_id,
        trade,
      );

      // Project or trade changed while the file was uploading.
      if (generation !== uploadGeneration.current) return;

      setUploadResponse(uploadResponse);
      setMetaFile((prev) => (prev ? { ...prev, valid: true } : prev));
      setRequestFinished(true);
    } catch (error) {
      console.error("Upload failed", error);
      if (generation !== uploadGeneration.current) return;
      setMetaFile((prev) => (prev ? { ...prev, valid: false } : prev));
      setRequestFinished(false);
    }
  };

  const fileSize = (size: number) => {
    if (size === 0) return "0 Bytes";
    const k = 1024;
    const sizes = ["Bytes", "KB", "MB", "GB", "TB"];
    const i = Math.floor(Math.log(size) / Math.log(k));
    return parseFloat((size / Math.pow(k, i)).toFixed(2)) + " " + sizes[i];
  };

  const handleRemoveFile = () => {
    setMetaFile(undefined);
  };

  const queryClient = useQueryClient();

  const handlePublish = async () => {
    if (!uploadResponse) return;

    setPublishing(true);

    try {
      // With a replace target the server diffs the model against what that
      // upload delivered last time and withdraws the difference; without one it
      // matches the file by name and starts a new model if none carries it yet.
      await publishFile(uploadResponse.filename, client_id, replaceTarget?.id);

      queryClient.invalidateQueries({ queryKey: ["projects"] });
      await publishedModels.refresh();

      notify({ severity: "success", title: `${metaFile?.file.name ?? "Das Modell"} wurde freigegeben.` });
      setMetaFile(undefined);
      setReplaceTarget(null);
    } catch (error) {
      console.error("Publish failed", error);
      // The server answers a failed publish with {"error": "..."}; show its
      // reason when there is one. metaFile and replaceTarget are left as they
      // are, so the same file can simply be published again.
      const reason =
        error instanceof ApiError && typeof error.body?.error === "string"
          ? error.body.error
          : null;
      notify({
        severity: "error",
        title: `${metaFile?.file.name ?? "Das Modell"} konnte nicht freigegeben werden.`,
        detail: reason ?? undefined,
      });
    } finally {
      setPublishing(false);
    }
  };

  const handleRemoveModel = async (source: ImportSource) => {
    // Confirmed on the row itself before this is reached.
    if (replaceTarget?.id === source.id) setReplaceTarget(null);

    try {
      await publishedModels.remove(source);
      notify({ severity: "success", title: `${source.file_name} wurde entfernt.` });
    } catch (error) {
      console.error("Removing the model failed", error);
      notify({
        severity: "error",
        title: `${source.file_name} konnte nicht entfernt werden.`,
        detail: "Das Modell ist noch im Graph.",
      });
    }
  };

  const downloadIDSFiles = async () => {
    try {
      const response = await DefaultService.getIdsFilesIdsFilesGet();
      const base64Zip = response.zip_file;

      // Decode the Base64 string and create a Blob
      const binaryZip = atob(base64Zip); // Decode Base64 to binary string
      const byteArray = new Uint8Array(binaryZip.length);
      for (let i = 0; i < binaryZip.length; i++) {
        byteArray[i] = binaryZip.charCodeAt(i);
      }
      const blob = new Blob([byteArray], { type: "application/zip" });

      // Create a URL for the blob and trigger the download
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = response.file_name ?? "ids_files.zip";
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
    } catch (error) {
      console.error("Error downloading IDS files:", error);
    }
  };

  // useDropzone for main plugin files
  const {
    getRootProps: getRootProps,
    getInputProps: getInputProps,
    isDragActive: isDragActive,
  } = useDropzone({
    onDrop: onDropFile,
    multiple: false,
    // Nothing to upload against until a building is selected.
    disabled: !project,
    //accept only IFC files
    accept: {
      "application/ifc": [".ifc"],
    },
  });
  return (
    <div className="grid h-full w-full grid-cols-[minmax(260px,1fr)_3fr] overflow-hidden bg-white">
      {/* Context column, after the Access Service: what everything on the right
          is scoped to, and nothing else. The instructions that used to sit at
          the bottom are now the tour in the corner. */}
      <aside className="bg-light text-primary flex h-full flex-col gap-5 overflow-y-auto p-6">
        <section className="flex flex-col gap-3">
          <Typography
            variant="overline"
            sx={{
              color: "text.secondary",
              lineHeight: 1.6
            }}>
            Kontext
          </Typography>

          <ProjectSelect setProject={selectProject} />

          <Typography variant="caption" sx={{
            color: "text.secondary"
          }}>
            Ein Modell gehört zu genau einem Gebäude und einem Gewerk. Use Case und Gebäude wählen Sie
            hier, das Gewerk über die Reiter rechts.
          </Typography>
        </section>

        <Divider />

        <section className="flex flex-col gap-1">
          <Typography
            variant="overline"
            sx={{
              color: "text.secondary",
              lineHeight: 1.6
            }}>
            Gewerk
          </Typography>
          <Typography variant="body2" className="font-bold">
            {trade}
          </Typography>
          <Typography variant="caption" sx={{
            color: "text.secondary"
          }}>
            {publishedModels.sources.length === 0
              ? "Noch kein Modell freigegeben."
              : `${publishedModels.sources.length} freigegebene(s) Modell(e).`}
          </Typography>
        </section>
      </aside>

      {/* Hauptbereich */}
      <div className="flex flex-grow flex-col overflow-hidden">
        <div className="flex-grow overflow-y-auto p-10">
          <Typography variant="h2" className="text-5xl">
            Modell hochladen
          </Typography>

          <div className="flex mt-5 w-full mb-10">
            <Tabs
              value={activeTab}
              onChange={(_, value) => {
                // A replace target belongs to the tab it was picked in; keeping
                // it armed across a switch would replace a model that is not
                // even on screen any more. The same goes for the upload: it was
                // validated against this trade's IDS and is filed under it.
                resetUpload();
                setActiveTab(value);
              }}
              className="w-full"
            >
              {TabsTexts.map((tab, index) => (
                <Tab key={index} label={tab} />
              ))}
            </Tabs>
            {/* Download IDS Button */}
            <Button
              variant="contained"
              color="primary"
              className="ml-4"
              startIcon={<Download />}
              onClick={downloadIDSFiles}
            >
              IDS
            </Button>
          </div>

          {/* REPLACE MODE BANNER */}

          {replaceTarget && (
            <Alert
              severity="info"
              className="mb-3"
              action={
                <Button color="inherit" size="small" onClick={() => setReplaceTarget(null)}>
                  Abbrechen
                </Button>
              }
            >
              Das nächste freigegebene Modell ersetzt <strong>{replaceTarget.file_name}</strong>.
              Was in der neuen Datei fehlt, wird aus dem Graph entfernt.
            </Alert>
          )}

          {/* MAIN FILES DROPZONE */}

          <Paper
            {...getRootProps()}
            variant="outlined"
            sx={{
              p: 4,
              textAlign: "center",
              borderColor: isDragActive ? "primary.main" : "grey.400",
              borderStyle: "dashed",
              borderWidth: 2,
              mb: 3,
              cursor: project ? "pointer" : "not-allowed",
            }}
          >
            <input {...getInputProps()} />
            {isDragActive ? (
              <>
                <UploadFileIcon />
                <Typography variant="body1" color="primary">
                  Drop the plugin files here...
                </Typography>
              </>
            ) : (
              <>
                <UploadFileIcon color="primary" />
                <Typography variant="body1" color="textPrimary">
                  Drag and Drop
                </Typography>
                <Typography variant="body2" color="textSecondary">
                  Format: IFC
                </Typography>
              </>
            )}
          </Paper>

          {/* LIST OF UPLOADED PLUGIN FILES */}

          {metaFile && (
            <Paper className="mb-4 p-2">
              <ListItem>
                <ListItemIcon>
                  <UploadFile color="primary" />
                </ListItemIcon>
                <div className="flex-grow">
                  <Typography variant="body1">{metaFile?.file.name}</Typography>
                  <Typography
                    variant="body2"
                    color="textSecondary"
                    className="pb-2"
                  >
                    {fileSize(metaFile?.file.size || 0)}
                  </Typography>
                  {metaFile?.steps.map((step, index) => (
                    <div key={index} className="flex items-center gap-2">
                      <Typography key={index} variant="body2" component="div">
                        {step}
                      </Typography>
                    </div>
                  ))}
                </div>
                <ListItemIcon className="flex gap-6">
                  <IconButton edge="end" onClick={() => handleRemoveFile()}>
                    <DeleteIcon />
                  </IconButton>
                  <Button
                    variant="contained"
                    color="primary"
                    onClick={handlePublish}
                    disabled={
                      metaFile.valid === false ||
                      metaFile.valid == null ||
                      !requestFinished ||
                      publishing
                    }
                  >
                    {replaceTarget ? "Ersetzen" : "Freigeben"}
                  </Button>
                </ListItemIcon>
              </ListItem>
            </Paper>
          )}
          {/* Only the published models. The list of stored files is gone with the
              files: nothing is kept any more, so it could only ever have shown
              objects waiting between an upload and its publish. */}
          <Typography variant="h2" className="text-4xl">
            Freigegebene Modelle
          </Typography>

          <PublishedModels
            sources={publishedModels.sources}
            isLoading={publishedModels.isLoading}
            error={publishedModels.error}
            isBusy={publishing}
            replaceTargetId={replaceTarget?.id}
            onReplace={setReplaceTarget}
            onRemove={handleRemoveModel}
          />
        </div>
      </div>

      <Tour tourKey={TOUR_KEY} moduleName={MODULE_NAME} panels={TOUR_PANELS} />
    </div>
  );
};

export default MainPage;
