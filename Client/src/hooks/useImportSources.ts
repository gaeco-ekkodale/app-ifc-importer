// Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
//
// This file is part of the gaeco platform system.
//
// Use of this file is governed by the terms of the license
// in LICENSE.md at the root of this repository.
// Unauthorized copying, modification, distribution, or use of this file,
// via any medium, is strictly prohibited except as expressly permitted
// under that license.

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo } from "react";
import { deleteImport, listImports, type ImportSource } from "../api/importsApi";
import type { Project } from "../api/models/Project";

/**
 * The models published against one building under one discipline, and the one
 * thing that can be done to them from the list: removing one.
 *
 * Narrowed by discipline because that is what the tabs mean: a model belongs to
 * the tab it was uploaded under and is listed only there.
 *
 * Replacing a model is not here - it runs through the upload form, because it
 * needs the same dropzone, the same IDS validation and the same progress.
 */
export const useImportSources = (project: Project | null, trade: string) => {
  const queryClient = useQueryClient();

  // Memoized so the callbacks below can depend on it without being rebuilt
  // on every render.
  const queryKey = useMemo(
    () => ["imports", project?.use_case_id, project?.building_node_id, trade],
    [project?.use_case_id, project?.building_node_id, trade],
  );

  const { data, isLoading, isError, error, refetch } = useQuery<ImportSource[], Error>({
    queryKey,
    queryFn: () => listImports(project!.use_case_id, project!.building_node_id, trade),
    // No building selected yet, so there is nothing to list rather than
    // something to fail at.
    enabled: Boolean(project?.use_case_id && project?.building_node_id),
    staleTime: 0,
  });

  /**
   * Removes a model and everything it delivered. Confirmed by the caller - this
   * only performs it and reports what happened.
   *
   * The row leaves the list before the request returns. Invalidating alone was
   * not enough to make the row go: a refetch that is served from an in-flight or
   * just-settled query leaves the old array in place, and the model appeared to
   * survive its own deletion. Dropping it from the cache first makes the list
   * show the outcome the user asked for, and the refetch that follows corrects
   * it if the server disagreed.
   */
  const remove = useCallback(
    async (source: ImportSource) => {
      const previous = queryClient.getQueryData<ImportSource[]>(queryKey);

      queryClient.setQueryData<ImportSource[]>(queryKey, (current) =>
        (current ?? []).filter((candidate) => candidate.id !== source.id),
      );

      try {
        return await deleteImport(source.id);
      } catch (error) {
        // Put it back: nothing was withdrawn, and a list that hides a model the
        // graph still has is worse than one that shows it.
        if (previous) queryClient.setQueryData(queryKey, previous);
        throw error;
      } finally {
        // Refetched either way. A failed removal may still have withdrawn part of
        // the model, and a stale list would hide that.
        await queryClient.invalidateQueries({ queryKey });
      }
    },
    [queryClient, queryKey],
  );

  const refresh = useCallback(
    () => queryClient.invalidateQueries({ queryKey }),
    [queryClient, queryKey],
  );

  return {
    sources: data ?? [],
    isLoading,
    error: isError ? (error?.message ?? "Die freigegebenen Modelle konnten nicht geladen werden.") : null,
    refresh,
    refetch,
    remove,
  };
};
