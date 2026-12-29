---
FileType: 🚥 Dev Item
Type: Chore
Status: Blocked
Priority: 🟡
Bucket: library
Cycle: 
DependsOn: 
StartDate: 
EndDate: 
tags: 
---
> [!todo] 2026-12-29: blocked on the "Create Parent Item" step, which only works by hand in Zotero desktop.

# Summary
3 annotated PDFs in Zotero have no parent item, so alexandria cannot track them and their 75 annotations are not exported.

# Development Plan
- [ ] In Zotero desktop, "Create Parent Item" on `YVP9DJFA` (49), `BF297TV7` (16) and `22U8QCIZ` (10)
- [ ] Run `alexandria annotations --apply`
- [ ] Decide whether the 4 unannotated standalone PDFs should be tracked too (`doctor` lists them)

# Dependencies
##### Depends on
- [[Annotation export]]
##### Requires
- Zotero desktop (by hand)

# Links
##### Relevant Docs
- [annotation-export](../design/annotation-export.md), D8
