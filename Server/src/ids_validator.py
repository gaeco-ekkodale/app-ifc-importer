# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

###############################################################################
# IDS Validator
###############################################################################

from typing import List

import ifcopenshell
from src.exceptions import IdsException
from ifctester import ids
import os


class IdsValidator():
    
    def __init__(self, file_url, storage_address):
        self.file_url = file_url
        # The object store's address including the scheme, e.g. http://gaeco-s3:8333.
        self.storage_address = storage_address.rstrip("/")
    
    """
    Check if file is not filtered and should be used for validation
    param: 
        domain: array of strings (lca, cost, or ifc_uploader)
        trades: array of strings (architektur, statik, or haustechnik)
        phases: arary of ints
    returns: True if file contains requested domain, trade and phase
    """
    def is_not_filtered(self, file: str, domains: List[str] = [], trades: List[str] = [], phases: List[int] = []):
        return (
            (len(domains) == 0 or any(domain.lower() in file for domain in domains))
            and (len(trades) == 0 or any(trade.lower() in file for trade in trades))
            and (len(phases) == 0 or any(("phase" + str(phase) + ".") in file for phase in phases))
        )
    
    """
    Parse IFC file
    returns: bucket name: str, file name: str
    """
    def parse_ifc_file_path(self):
        prefix = f"{self.storage_address}/"
        if self.file_url.startswith(prefix):
            relative_path = self.file_url[len(prefix):]
        else:
            relative_path = self.file_url

        split_path = relative_path.split("/", 1)
        if len(split_path) < 2:
            return "", relative_path
        return split_path
    
    """
    Validate the IFC file with a specific IDS file and a IFC model
    returns: dict(ids_file: str, ids_spec, report)
    """
    def check_ids_file(self, ids_file: tuple[str, bytes], ifc_model: ifcopenshell.file):
        name, file = ids_file
        ids_spec = ids.open(file)
        if not ids_spec or not ids_spec.specifications:
            raise IdsException(f"Invalid or empty IDS spec for {name}")
        ids_spec.validate(ifc_model)
        
        custom_report = []
        for specification in ids_spec.specifications:
            failed_entities = []
            if specification.failed_entities:
                for entity in specification.failed_entities:
                    info = entity.get_info()
                    failed_entities.append({
                        "type": info.get("type"),
                        "GlobalId": info.get("GlobalId")
                    })
            if failed_entities:
                custom_report.append({
                    "name": specification.name,
                    "description": specification.description,
                    "instructions": specification.instructions,
                    "failed_entities": failed_entities,
                })
             
        title = os.path.splitext(os.path.basename(name))[0]
                   
        return {"ids_file": title, "ids_spec": ids_spec, "report": custom_report}
    
    """
    Validate the IFC file with multiple IDS files and a IFC model
    returns: array of dict(ids_file: str, id_spec, report)
    """
    def check_ids_files(self, ids_files: List[tuple[str, bytes]], ifc_model: ifcopenshell.file):
        reports = []
        for ids_file in ids_files.items():
            report = self.check_ids_file(ids_file, ifc_model)
            reports.append(report)
        return reports
            


    
