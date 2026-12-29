---
FileType: 🚥 Dev Item
Type: Feature
Status: Backlog
Priority: 🟡
Bucket: annotations
Cycle: 
DependsOn: 
StartDate: 
EndDate: 
tags: 
---
# Summary
Setting an archived paper back to To Read uploads a fresh PDF without its old highlights. The raw records hold everything needed to put them back.

# Development Plan
- [ ] If the old attachment is still in the Zotero trash, restore it instead of uploading (tested by hand on 2026-12-28: file and highlights come back intact)
- [ ] Otherwise recreate the annotations from `.annotations/<key>.json` on the new attachment
- [ ] Make sure the restored ones are not exported twice
- [ ] Design note first: it adds a new kind of Zotero write

# Dependencies
##### Depends on
- [[Annotation export]]
##### Requires
- Approval for a live test in Zotero

# Links
##### Relevant Docs
- [annotation-export](../design/annotation-export.md), sections 5 and 8
