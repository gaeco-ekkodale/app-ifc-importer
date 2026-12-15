# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""Generates _docker/gaeco/mont-ifcfile.ttl and _docker/gaeco/mont-ifcfile.guideline.

    python -I tools/MontIfcFile/generate_mont_ifcfile.py

One class, mont:IfcFileResource (subclass of mont:DigitalResource, CRMdig D1 Digital Object): the
published IFC file of one upload of the IFC importer, linked to the IfcProject of that upload via
mont:isAbout. The importer writes one such node per upload (Server/src/file_reference.py); the
identifiers below and there have to match. Viewer-neutral: nothing in it names a viewer, and the
source format and element key scheme are values (sourceFormat=ifc, elementKeyScheme=ifc-globalid).
Ids are UUIDv5, so the output is stable between runs. Same shape as the iLEEN generator
(iLEEN repo, tools/MontIleen/generate_mont_ileen.py).
"""

import json
import os
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "..", "_docker", "gaeco")

MONT = "https://gaeco.ekkodale.com/ontology/mont#"
CLASS_ID = MONT + "IfcFileResource"
PROP_BASE = "https://gaeco.ekkodale.com/ontology/mont/IfcFileResource/"
# The AdapterHost recognises digital resources by this word in the classification name
# (useAutoSelectViewer.ts), like 'Tileset (DigitalResource)' of iLEEN.
CLASS_NAME = "IFC File (DigitalResource)"
NS = uuid.uuid5(uuid.NAMESPACE_URL, "https://gaeco.ekkodale.com/ontology/mont-ifcfile")

# isAbout target: the IfcProject node the importer delivers per upload (BuildingAttachment's
# IFC_PROJECT_CLASS_TYPE default).
RANGE = ["https://identifier.buildingsmart.org/uri/buildingsmart/ifc/4.3/class/IfcProject"]

# (code, name, required, description)
PROPERTIES = [
    ("Name", "Name", False, "Display name of the file reference, the file name (InstanceNaming: identifier ends with /Name)."),
    ("mediaType", "Media Type", True, "Media type of the file, application/x-step - the ContentType of the PublishedIfcFile event."),
    ("sourceFormat", "Source Format", True, "Format of the file, ifc."),
    ("elementKeyScheme", "Element Key Scheme", True, "How elements inside the file are keyed, ifc-globalid."),
    ("importSourceId", "Import Source Id", True, "Id of the upload (import source) in the IFC importer; Id of the PublishedIfcFile event."),
    ("bucket", "Bucket", True, "Object storage bucket the file is archived in."),
    ("objectKey", "Object Key", True, "Object key of the current version of the file in the bucket."),
    ("etag", "ETag", False, "ETag of the current version of the file."),
    ("trade", "Trade", False, "Trade (Gewerk) the model was uploaded under, e.g. Architektur."),
    ("fileName", "File Name", True, "Name of the file as it was published."),
    # Read by the AdapterHost by local name (extractPropertyValue): Format/FormatDetails select the
    # viewer, Link is what the viewer gets - the node's own id, since it gets no node id otherwise.
    ("Format", "Format", True, "MIME type for the AdapterHost viewer selection, application/x-step."),
    ("FormatDetails", "Format Details", True, "File extension for the AdapterHost viewer selection, .ifc."),
    ("Link", "Link", True, "urn:gaeco:file-reference:<node id> - the AdapterHost opens a resource only with a Link; viewers read the file reference's own id from it."),
]
STORAGE_STRING = 4


def uid(*parts):
    return str(uuid.uuid5(NS, "|".join(parts)))


def guideline():
    counter = iter(range(1, 10000))
    nxt = lambda: str(next(counter))

    root_id = nxt()
    complex_data = {"$id": nxt(), "Items": {"$id": nxt(), "$values": []}, "Name": "", "Description": None,
                    "Identifier": uid("complex"), "Definition": None, "Status": 0, "Version": "",
                    "ID": uid("complex-id")}
    domain_id = nxt()
    classifications_id = nxt()
    cls_id = nxt()
    children_id = nxt()
    cps_id = nxt()

    prop_set = None
    prop_refs = []
    cps = []
    for sort, (code, name, required, description) in enumerate(PROPERTIES):
        identifier = PROP_BASE + code
        cp_id = nxt()
        pa_id = nxt()
        p_id = nxt()
        prop = {"$id": p_id, "$type": "Guideline.Model.Model.PropertySimple, Guideline.Model",
                "Max": None, "MaxIsInclusive": False, "Min": None, "MinIsInclusive": False,
                "StorageType": STORAGE_STRING, "UnitType": None, "UnitAbbreviation": None,
                "Code": code, "Name": name, "Description": description, "Identifier": identifier,
                "Definition": description, "Status": 0, "Version": "", "ID": identifier}
        if prop_set is None:
            ps_id = nxt()
            prop_set = {"$id": ps_id, "Definition": None, "Description": None,
                        "Identifier": uid("pset"), "Name": "IfcFile", "Status": 0, "Version": "",
                        "ID": uid("pset")}
            ps_value = prop_set
        else:
            ps_value = {"$ref": prop_set["$id"]}
        cps.append({
            "$id": cp_id, "IsReadonly": False, "IsRequired": required, "DefaultValue": None,
            "PropertyAssignment": {"$id": pa_id,
                                   "$type": "Guideline.Model.Model.PropertySimpleAssignment, Guideline.Model",
                                   "Max": None, "MaxIsInclusive": False, "Min": None, "MinIsInclusive": False,
                                   "Property": prop, "ID": uid("assignment", code)},
            "PropertySet": ps_value, "SortNumber": sort, "Reference": None, "Definition": None,
            "Description": description, "Identifier": identifier, "Name": name, "Status": 0,
            "Version": "", "ID": identifier})
        prop_refs.append({"$ref": p_id})

    classification = {
        "$id": cls_id, "Parent": None, "Children": {"$id": children_id, "$values": []},
        "ClassificationProperties": {"$id": cps_id, "$values": cps},
        "Code": "IfcFileResource",
        "Definition": "Published IFC file of one upload of the IFC importer, CRMdig D1 Digital Object, subclass of mont:DigitalResource.",
        "Description": "One node per upload, written by the IFC importer, linked to the IfcProject of the upload via mont:isAbout. Names the archived file (bucket, object key, etag); viewers load the file from there and resolve elements through the element key scheme.",
        "Identifier": CLASS_ID, "Name": CLASS_NAME, "Status": 0, "Version": "1.0", "ID": CLASS_ID}

    domain = {"$id": domain_id,
              "Classifications": {"$id": classifications_id, "$values": [classification]},
              "Properties": {"$id": nxt(), "$values": prop_refs},
              "PropertySets": {"$id": nxt(), "$values": [{"$ref": prop_set["$id"]}]},
              "Definition": None, "Description": None, "Identifier": uid("domain"),
              "Name": "mont IFC file", "Status": 0, "Version": "1.0", "ID": uid("domain")}

    return {"$id": root_id, "SchemaVersion": "3.0", "ComplexData": complex_data, "Domain": domain,
            "Definition": None,
            "Description": "File references of published IFC models (IFC importer), viewer-neutral.",
            "Identifier": uid("guideline"), "Name": "mont - IFC file extension", "Status": 0,
            "Version": "1.0", "ID": uid("guideline-id")}


def ttl():
    lines = [
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .",
        "@prefix owl:  <http://www.w3.org/2002/07/owl#> .",
        "@prefix dcterms: <http://purl.org/dc/terms/> .",
        "@prefix mont: <https://gaeco.ekkodale.com/ontology/mont#> .",
        "",
        "# GENERATED by tools/MontIfcFile/generate_mont_ifcfile.py - do not edit by hand.",
        "# IFC importer extension of the mont document ontology (mont.ttl, CIDOC CRM / CRMdig).",
        "# Upload as its own ontology next to mont.ttl: the InstanceService expands domain x range per file,",
        "# so this file adds exactly IfcFileResource -isAbout-> IfcProject.",
        "# The guideline names the class 'IFC File (DigitalResource)': the AdapterHost recognises digital",
        "# resources by that word in the classification name.",
        "",
        "<https://gaeco.ekkodale.com/ontology/mont-ifcfile>",
        "    a owl:Ontology ;",
        '    rdfs:label "mont IFC file extension" ;',
        '    rdfs:comment "Published IFC files of the IFC importer, one per upload, linked to the IfcProject of the upload via CIDOC CRM P129 is about." ;',
        '    dcterms:publisher "ekkodale GmbH" .',
        "",
        "### Class",
        "mont:IfcFileResource a rdfs:Class, owl:Class ;",
        "    rdfs:subClassOf mont:DigitalResource ;",
        '    rdfs:label "IFC File Resource" ;',
        '    rdfs:comment "The published IFC file of one upload. Written by the IFC importer, which owns the file. A digital object in the sense of D1_Digital_Object of CRMdig, therefore a mont:DigitalResource." .',
        "",
        "### Datatype properties (documentation only)",
        "# Values live on the node as guideline properties (gaeco/mont-ifcfile.guideline of the package).",
        "",
    ]
    for code, name, _required, description in PROPERTIES:
        lines += [f"<{PROP_BASE}{code}> a owl:DatatypeProperty ;",
                  f'    rdfs:label "{name}" ;',
                  f'    rdfs:comment "{description}" ;',
                  "    rdfs:domain mont:IfcFileResource .", ""]
    lines += [
        "### Object property",
        "# mont:isAbout is declared in mont.ttl; re-declared here with the IfcFileResource domain/range.",
        "mont:isAbout a owl:ObjectProperty ;",
        '    rdfs:label "is about" ;',
        '    rdfs:comment "Links the file of an upload to the IfcProject of that upload. To be treated as P129_is_about of CIDOC CRM." ;',
        "    rdfs:domain mont:IfcFileResource ;",
        "    rdfs:range " + ",\n        ".join(f"<{r}>" for r in RANGE) + " .",
        "",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    with open(os.path.join(OUT, "mont-ifcfile.ttl"), "w", encoding="utf-8", newline="\n") as f:
        f.write(ttl())
    with open(os.path.join(OUT, "mont-ifcfile.guideline"), "w", encoding="utf-8-sig", newline="\n") as f:
        json.dump(guideline(), f, ensure_ascii=False, separators=(",", ":"))
    print("wrote _docker/gaeco/mont-ifcfile.ttl and _docker/gaeco/mont-ifcfile.guideline")
