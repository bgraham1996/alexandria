---
FileType: 🚥 Dev Item
Type: Enhancement
Status: Backlog
Priority: 🟢
Bucket: ledger
Cycle: 
DependsOn: 
StartDate: 
EndDate: 
tags: 
---
# Summary
Notes get an `alexandria_id` when `import` or `sync` writes to them. On 2026-12-29, 808 of the 1,025 notes in the ledger had none, and there is no decision yet on how the rest get one.

# Development Plan
- [ ] Decide: fill them all in at once, or leave each until `import` or `sync` next touches it
- [ ] If all at once: dry run first, back up the notes, and use one ID per paper even when it has several notes

# Dependencies
##### Depends on
-
##### Requires
- Approval before writing to that many vault notes

# Links
##### Relevant Docs
- [storage-tiering](../design/storage-tiering.md), section 8
