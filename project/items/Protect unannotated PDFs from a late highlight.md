---
FileType: 🚥 Dev Item
Type: Tech-Debt
Status: Backlog
Priority: 🟢
Bucket: sync
Cycle: 
DependsOn: 
StartDate: 
EndDate: 
tags: 
---
# Summary
An annotated PDF is trashed and checked again, but an unannotated one is still deleted outright. A first highlight that syncs between the check and the delete would be lost, because annotating does not change the version Zotero compares.

# Development Plan
- [ ] Choose: trash these too, or delete conditional on the library version (`412` if anything changed)
- [ ] Test on the fake Zotero, with a highlight arriving mid-delete

# Dependencies
##### Depends on
- [[Annotation export]]
##### Requires
-

# Links
##### Relevant Docs
- [annotation-export](../design/annotation-export.md), D5
