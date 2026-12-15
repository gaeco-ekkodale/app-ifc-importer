// Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
//
// This file is part of the gaeco platform system.
//
// Use of this file is governed by the terms of the license
// in LICENSE.md at the root of this repository.
// Unauthorized copying, modification, distribution, or use of this file,
// via any medium, is strictly prohibited except as expressly permitted
// under that license.

import { useEffect, useEffectEvent, useState } from "react";
import { Autocomplete, Box, FormLabel, TextField, Typography, createFilterOptions } from "@mui/material";
import { useProjects, useUseCases } from "../hooks/useProjects";
import { Project, UseCase } from "../api";
import { usePlugin } from "../plugin";

type ProjectSelectProps = {
  setProject: (project: Project | null) => void;
};

const keyOf = (project: Project | null) => (project ? `${project.use_case_id}:${project.building_node_id}` : "");

const useCaseFilter = createFilterOptions<UseCase>({ matchFrom: "any", stringify: (useCase) => useCase.name });
const buildingFilter = createFilterOptions<Project>({
  matchFrom: "any",
  stringify: (project) => `${project.project_code} ${project.building_name}`,
});

/**
 * The use case first, then a building in it. A use case only filters the data: the same
 * building is listed in every use case it is visible in, and stays selected when the use
 * case changes if it is visible there too.
 */
const ProjectSelect = ({ setProject }: ProjectSelectProps) => {
  const { useCases, isLoading: useCasesLoading, isError: useCasesError } = useUseCases();
  const { projects, isLoading: projectsLoading, isError: projectsError, error } = useProjects();
  const { selection } = usePlugin();

  const [useCaseId, setUseCaseId] = useState<string | null>(null);
  const [buildingId, setBuildingId] = useState<string | null>(null);

  // The use case of the host's selection, else the first one, once the list has arrived.
  if (useCaseId === null && useCases && useCases.length > 0) {
    const fromHost = useCases.find((useCase) => useCase.id === selection?.useCaseId);
    setUseCaseId((fromHost ?? useCases[0]).id);
  }

  const useCase = useCases?.find((candidate) => candidate.id === useCaseId) ?? null;
  const buildings = projects?.filter((project) => project.use_case_id === useCaseId) ?? [];
  // The chosen building if the use case shows it, else the first one.
  const building =
    buildings.find((project) => project.building_node_id === buildingId) ?? buildings[0] ?? null;

  // The parent passes a new setProject on every render; announcing the same building again
  // would reset its upload.
  const announce = useEffectEvent(() => setProject(building));
  const selectedKey = keyOf(building);
  useEffect(() => announce(), [selectedKey]);

  return (
    <div className="mt-2 flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <FormLabel focused htmlFor="select-use-case">
          Use Case
        </FormLabel>
        <Autocomplete
          id="select-use-case"
          size="small"
          options={useCases ?? []}
          value={useCase}
          loading={useCasesLoading}
          disableClearable={useCase !== null}
          getOptionLabel={(option) => option.name}
          isOptionEqualToValue={(option, value) => option.id === value.id}
          filterOptions={useCaseFilter}
          onChange={(_event, value) => value && setUseCaseId(value.id)}
          noOptionsText={useCasesError ? "Use Cases konnten nicht geladen werden." : "Kein Use Case"}
          renderInput={(params) => <TextField {...params} placeholder="Use Case wählen" />}
        />
        {/* The server lists only the use cases assigned to this app. */}
        {useCases?.length === 0 && !useCasesError && (
          <div className="border-primary bg-light mt-1 rounded border px-3 py-2">
            <Typography variant="body2">
              Kein Use Case verfügbar. Der App muss in PlatformConfig ein Use Case zugewiesen werden.
            </Typography>
          </div>
        )}
      </div>

      <div className="flex flex-col gap-1">
        <FormLabel focused htmlFor="select-project">
          Gebäude
        </FormLabel>
        <Autocomplete
          id="select-project"
          size="small"
          options={buildings}
          value={building}
          loading={projectsLoading}
          disabled={useCase === null}
          disableClearable={building !== null}
          getOptionLabel={(option) => option.building_name || option.project_code}
          isOptionEqualToValue={(option, value) => keyOf(option) === keyOf(value)}
          filterOptions={buildingFilter}
          onChange={(_event, value) => value && setBuildingId(value.building_node_id)}
          noOptionsText={
            projectsError ? `Fehler: ${error?.message}` : "Keine Gebäude in diesem Use Case"
          }
          renderOption={({ key, ...props }, option) => (
            <Box component="li" key={key} {...props} sx={{ display: "block !important", py: 0.75 }}>
              <Typography variant="body2" noWrap>
                {option.building_name}
              </Typography>
              <Typography variant="caption" color="textSecondary" noWrap component="div">
                {option.project_code}
              </Typography>
            </Box>
          )}
          renderInput={(params) => <TextField {...params} placeholder="Gebäude suchen" />}
        />
      </div>
    </div>
  );
};

export default ProjectSelect;
