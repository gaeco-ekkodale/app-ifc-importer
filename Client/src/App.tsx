// Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
//
// This file is part of the gaeco platform system.
//
// Use of this file is governed by the terms of the license
// in LICENSE.md at the root of this repository.
// Unauthorized copying, modification, distribution, or use of this file,
// via any medium, is strictly prohibited except as expressly permitted
// under that license.

import { useAuth } from "react-oidc-context";
import "./index.css";
import { Route, Routes } from "react-router-dom";
import { useEffect, useState } from "react";
import { CssBaseline } from "@mui/material";
import { ThemeProvider } from "@mui/material/styles";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { OpenAPI } from "./api";
import MainPage from "./components/MainPage";
import { GERMAN_PROGRESS_TEXTS } from "./features/progress/progressBoard";
import ProgressSnackbar from "./features/progress/ProgressSnackbar";
import theme from "./theme";
import { PluginProvider, type PluginProps } from "./plugin";

OpenAPI.BASE = import.meta.env.VITE_API_URL;

/**
 * The plugin the PluginHost loads (exposed module `App`). It reads the user's
 * token of the client app-ifc-importer from the host's auth context and the host's props
 * (selection, viewers) defensively, so it also runs without a viewer bar.
 */
function App(props: PluginProps) {
  const auth = useAuth();
  const [queryClient] = useState(() => new QueryClient());

  useEffect(() => {
    OpenAPI.TOKEN = auth.user?.access_token || undefined;
  }, [auth.user?.access_token]);

  return (
    <div className="h-full bg-white">
      <QueryClientProvider client={queryClient}>
        <ThemeProvider theme={theme}>
          <CssBaseline />
          <ProgressSnackbar texts={GERMAN_PROGRESS_TEXTS} locale="de-DE" />
          <PluginProvider props={props}>
            <Routes>
              <Route path="/*" element={<MainPage />} />
            </Routes>
          </PluginProvider>
        </ThemeProvider>
      </QueryClientProvider>
    </div>
  );
}

export default App;
