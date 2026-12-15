// Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
//
// This file is part of the gaeco platform system.
//
// Use of this file is governed by the terms of the license
// in LICENSE.md at the root of this repository.
// Unauthorized copying, modification, distribution, or use of this file,
// via any medium, is strictly prohibited except as expressly permitted
// under that license.

import { createContext, useContext, type ComponentType, type ReactNode } from "react";

/** What is selected, shared by the app and the viewers of the PluginHost. */
export type Selection = { nodeId: string; classification?: string; useCaseId?: string };

/** A file a format viewer shows. */
export type FileRef = { url: string; format?: string; mimeType?: string; title?: string };

/** The props the PluginHost passes to every plugin. */
export type PluginProps = {
  showSnackbar?: (message: string, severity?: "success" | "info" | "warning" | "error", options?: unknown) => void;
  /** What is selected, shared by the app and the viewers. */
  selection?: Selection | null;
  /** Changes the selection; showViewers opens the viewer bar. */
  select?: (selection: Selection | null, options?: { showViewers?: boolean }) => void;
  /** Shows a file in the matching format viewer (PDF, IFC ...). */
  FileViewer?: ComponentType<{ file: FileRef }>;
};

/**
 * The host's props, read defensively: a PluginHost without a viewer bar, or the
 * standalone app, passes none of them.
 */
export type Plugin = {
  selection: Selection | null;
  select: (selection: Selection | null, options?: { showViewers?: boolean }) => void;
  FileViewer: ComponentType<{ file: FileRef }> | null;
};

const PluginContext = createContext<Plugin>({ selection: null, select: () => {}, FileViewer: null });

export const PluginProvider = ({ props, children }: { props: PluginProps; children: ReactNode }) => (
  <PluginContext.Provider
    value={{
      selection: props.selection ?? null,
      select: (selection, options) => props.select?.(selection, options),
      FileViewer: props.FileViewer ?? null,
    }}
  >
    {children}
  </PluginContext.Provider>
);

// eslint-disable-next-line react-refresh/only-export-components
export const usePlugin = () => useContext(PluginContext);
