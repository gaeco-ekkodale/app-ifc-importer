// Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
//
// This file is part of the gaeco platform system.
//
// Use of this file is governed by the terms of the license
// in LICENSE.md at the root of this repository.
// Unauthorized copying, modification, distribution, or use of this file,
// via any medium, is strictly prohibited except as expressly permitted
// under that license.

import type { Body_upload_file_upload__post } from "./models/Body_upload_file_upload__post";
import type { FilePublishResponse } from "./models/FilePublishResponse";
import type { FileUploadResponse } from "./models/FileUploadResponse";
import { OpenAPI } from "./core/OpenAPI";
import { request as __request } from "./core/request";
import type { CancelablePromise } from "./core/CancelablePromise";

/**
 * The published-models endpoints.
 *
 * Hand-written rather than generated, and kept out of `services/` so a
 * regeneration of the client cannot quietly drop it. `DefaultService` is
 * generated from the OpenAPI document and carries the "do not edit" banner;
 * everything here would be lost the next time `generate-client` runs.
 */

/** One IFC model published against a building. */
export type ImportSource = {
  id: string;
  use_case_id: string;
  file_name: string;
  building_node_id: string;
  /** The discipline it was uploaded under - the tab it belongs to. */
  trade: string;
  updated_at?: string | null;
  /** The upload's file reference in the graph, if it has one. */
  file_node_id?: string | null;
};

/** What removing an upload took out of the graph. */
export type WithdrawalSummary = {
  import_source_id: string;
  file_name: string;
  withdrawn_node_count: number;
};

/**
 * The models published against one building, under one discipline.
 *
 * Narrowed by both rather than listing the whole use case: the list sits under
 * the tab it belongs to, and the form always publishes against the building
 * that is selected, from the tab that is open.
 */
export const listImports = (
  useCaseId: string,
  buildingNodeId: string,
  trade: string,
): CancelablePromise<Array<ImportSource>> =>
  __request(OpenAPI, {
    method: "GET",
    url: "/imports",
    query: {
      use_case_id: useCaseId,
      building_node_id: buildingNodeId,
      trade,
    },
    errors: {
      401: "Unauthorized - missing or invalid bearer token",
      422: "Validation Error",
    },
  });

/**
 * How many nodes this upload currently has in the graph.
 *
 * Shown on the row, because "remove" is otherwise a button whose consequences
 * are invisible until they have happened.
 */
export const countImportNodes = (importSourceId: string): CancelablePromise<number> =>
  __request(OpenAPI, {
    method: "GET",
    url: "/imports/{import_source_id}/nodes",
    path: { import_source_id: importSourceId },
    errors: {
      401: "Unauthorized - missing or invalid bearer token",
      404: "Upload not found",
    },
  });

/**
 * Withdraw everything an upload delivered, then forget the upload.
 *
 * The explicit "this model is not part of the building any more". A
 * replacement withdraws only what fell out of the file; this withdraws all of
 * it, and it cannot be undone.
 */
export const deleteImport = (
  importSourceId: string,
): CancelablePromise<WithdrawalSummary> =>
  __request(OpenAPI, {
    method: "DELETE",
    url: "/imports/{import_source_id}",
    path: { import_source_id: importSourceId },
    errors: {
      401: "Unauthorized - missing or invalid bearer token",
      404: "Upload not found",
    },
  });

/**
 * Publish a validated IFC file against the selected building.
 *
 * Wraps the generated `publishFilePublishPost` so a replacement can name the
 * upload it is replacing. Without an ID the server matches the file by name and
 * starts a new upload if none carries it yet; with one it diffs the model
 * against what that upload delivered last time and withdraws the difference,
 * whatever the file happens to be called now.
 */
export const publishFile = (
  filename: string,
  clientId: string,
  importSourceId?: string,
): CancelablePromise<FilePublishResponse> =>
  __request(OpenAPI, {
    method: "POST",
    url: "/publish/",
    query: {
      filename,
      client_id: clientId,
      import_source_id: importSourceId,
    },
    errors: {
      401: "Unauthorized - missing or invalid bearer token",
      422: "Validation Error",
      500: "Internal Server Error",
    },
  });

/**
 * Upload an IFC file for validation against the selected building.
 *
 * Wraps the generated `uploadFileUploadPost` so the use case, the building's node
 * GUID and the discipline travel with the object. The use case is the one the
 * building was selected in; the upload is written through it. The publish resolves the building by that
 * GUID - a building code is a property value, two buildings may carry the same
 * one, and resolving by it would attach the model to whichever row came back
 * first - and files the model under the discipline.
 *
 * `trades` and `trade` are not the same thing: the first selects which IDS the
 * file is checked against and may grow to several, the second is the one tab the
 * model belongs to.
 */
export const uploadFile = (
  projectCode: string,
  clientId: string,
  formData: Body_upload_file_upload__post,
  trades: string[],
  useCaseId: string,
  buildingNodeId: string,
  trade: string,
): CancelablePromise<FileUploadResponse> =>
  __request(OpenAPI, {
    method: "POST",
    url: "/upload/",
    query: {
      project_code: projectCode,
      client_id: clientId,
      trades,
      use_case_id: useCaseId,
      building_node_id: buildingNodeId,
      trade,
    },
    formData,
    mediaType: "multipart/form-data",
    errors: {
      401: "Unauthorized - missing or invalid bearer token",
      422: "Validation Error",
      500: "Internal Server Error",
    },
  });

/**
 * The current version of an upload's IFC file, as a blob. Fetched with this
 * app's token: a viewer gets a `blob:` URL of it, not an address it would have to
 * authenticate against.
 */
export const downloadImportFile = async (importSourceId: string): Promise<Blob> => {
  const token = typeof OpenAPI.TOKEN === "string" ? OpenAPI.TOKEN : undefined;
  const response = await fetch(`${OpenAPI.BASE}/imports/${encodeURIComponent(importSourceId)}/file`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!response.ok) throw new Error(`The file could not be loaded (${response.status}).`);
  return await response.blob();
};
