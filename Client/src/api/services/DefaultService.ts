// Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
//
// This file is part of the gaeco platform system.
//
// Use of this file is governed by the terms of the license
// in LICENSE.md at the root of this repository.
// Unauthorized copying, modification, distribution, or use of this file,
// via any medium, is strictly prohibited except as expressly permitted
// under that license.

/* generated using openapi-typescript-codegen -- do not edit */
/* istanbul ignore file */
/* tslint:disable */
/* eslint-disable */
import type { Body_get_ids_files_ids_files__get } from '../models/Body_get_ids_files_ids_files__get';
import type { Body_upload_file_upload__post } from '../models/Body_upload_file_upload__post';
import type { FileListResponse } from '../models/FileListResponse';
import type { FilePublishResponse } from '../models/FilePublishResponse';
import type { FileUploadResponse } from '../models/FileUploadResponse';
import type { Project } from '../models/Project';
import type { UseCase } from '../models/UseCase';
import type { CancelablePromise } from '../core/CancelablePromise';
import { OpenAPI } from '../core/OpenAPI';
import { request as __request } from '../core/request';
export class DefaultService {
    /**
     * Read Use Cases
     * The use cases the user may read, by name.
     * @returns UseCase Successful Response
     * @throws ApiError
     */
    public static readUseCasesUseCasesGet(): CancelablePromise<Array<UseCase>> {
        return __request(OpenAPI, {
            method: 'GET',
            url: '/use-cases',
            errors: {
                401: `Unauthorized - missing or invalid bearer token`,
            },
        });
    }
    /**
     * Read Projects
     * @returns Project Successful Response
     * @throws ApiError
     */
    public static readProjectsProjectsGet(): CancelablePromise<Array<Project>> {
        return __request(OpenAPI, {
            method: 'GET',
            url: '/projects',
            errors: {
                401: `Unauthorized - missing or invalid bearer token`,
            },
        });
    }
    /**
     * Upload File
     * Upload an IFC file, store it in the object store, and notify Kafka and WebSocket clients.
     * @param projectCode
     * @param clientId
     * @param formData
     * @param trades
     * @returns FileUploadResponse Successful Response
     * @throws ApiError
     */
    public static uploadFileUploadPost(
        projectCode: string,
        clientId: string,
        formData: Body_upload_file_upload__post,
        trades?: Array<string>,
    ): CancelablePromise<FileUploadResponse> {
        return __request(OpenAPI, {
            method: 'POST',
            url: '/upload/',
            query: {
                'project_code': projectCode,
                'client_id': clientId,
                'trades': trades,
            },
            formData: formData,
            mediaType: 'multipart/form-data',
            errors: {
                401: `Unauthorized - missing or invalid bearer token`,
                422: `Validation Error`,
                500: `Internal Server Error`,
            },
        });
    }
    /**
     * Publish File
     * Publish an IFC file, store it in the object store, and create a Database Entry and notify WebSocket clients.
     * @param filename
     * @param clientId
     * @returns FilePublishResponse Successful Response
     * @throws ApiError
     */
    public static publishFilePublishPost(
        filename: string,
        clientId: string,
    ): CancelablePromise<FilePublishResponse> {
        return __request(OpenAPI, {
            method: 'POST',
            url: '/publish/',
            query: {
                'filename': filename,
                'client_id': clientId,
            },
            errors: {
                401: `Unauthorized - missing or invalid bearer token`,
                422: `Validation Error`,
                500: `Internal Server Error`,
            },
        });
    }
    /**
     * List Files
     * List all IFC files for a specific project folder in the object store.
     * @param projectCode
     * @returns FileListResponse Successful Response
     * @throws ApiError
     */
    public static listFilesFilesGet(
        projectCode: string,
    ): CancelablePromise<FileListResponse> {
        return __request(OpenAPI, {
            method: 'GET',
            url: '/files/',
            query: {
                'project_code': projectCode,
            },
            errors: {
                401: `Unauthorized - missing or invalid bearer token`,
                422: `Validation Error`,
                500: `Internal Server Error`,
            },
        });
    }
    /**
     * Get Ids Files
     * Retrieve all IDS files from the object store, zip them, encode as Base64, and send as JSON.
     * @param requestBody
     * @returns any Successful Response
     * @throws ApiError
     */
    public static getIdsFilesIdsFilesGet(
        requestBody?: Body_get_ids_files_ids_files__get,
    ): CancelablePromise<any> {
        return __request(OpenAPI, {
            method: 'GET',
            url: '/ids-files/',
            body: requestBody,
            mediaType: 'application/json',
            errors: {
                401: `Unauthorized - missing or invalid bearer token`,
                422: `Validation Error`,
                500: `Internal Server Error`,
            },
        });
    }
}
