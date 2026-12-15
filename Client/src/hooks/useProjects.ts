// Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
//
// This file is part of the gaeco platform system.
//
// Use of this file is governed by the terms of the license
// in LICENSE.md at the root of this repository.
// Unauthorized copying, modification, distribution, or use of this file,
// via any medium, is strictly prohibited except as expressly permitted
// under that license.

import { useQuery } from "@tanstack/react-query";
import { DefaultService } from "../api/services/DefaultService";
import { Project } from "../api/models/Project";
import { UseCase } from "../api/models/UseCase";

export const useProjects = () => {
  const { data, isLoading, isError, error } = useQuery<Array<Project>, Error>({
    queryKey: ["projects"],
    queryFn: () => DefaultService.readProjectsProjectsGet(),
    staleTime: 5 * 60 * 1000,
    retry: 3,
  });

  return { projects: data, isLoading, isError, error };
};

export const useUseCases = () => {
  const { data, isLoading, isError, error } = useQuery<Array<UseCase>, Error>({
    queryKey: ["use-cases"],
    queryFn: () => DefaultService.readUseCasesUseCasesGet(),
    staleTime: 5 * 60 * 1000,
    retry: 3,
  });

  return { useCases: data, isLoading, isError, error };
};
