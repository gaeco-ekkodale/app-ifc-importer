# Before you start

- An administrator has assigned the use case to the app **IFC Importer** in Platform Config. Without an
  assigned use case the app says *"Kein Use Case verfügbar. Der App muss in PlatformConfig ein Use Case
  zugewiesen werden."*
- The use case contains the building (IBPDI `Building`) and may read buildings and portfolios.
- One of your user groups has Read (to see models) or Write (to upload, release, replace and remove) on
  the file reference `IfcFile` (`mont#IfcFileResource`) in the use case. The use case itself needs Write
  on the IFC classes the model contains, on `IfcFile` and on the link from the building to the model.
- The IFC 4.3 guideline and ontology are published.
