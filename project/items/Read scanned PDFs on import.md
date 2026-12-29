---
FileType: 🚥 Dev Item
Type: Feature
Status: Backlog
Priority: 🟡
Bucket: import
Cycle: 
DependsOn: 
StartDate: 
EndDate: 
tags: 
---
# Summary
`import` cannot read PDFs with no text layer, so scans have to be identified by hand.

# Development Plan
- [ ] Pick an OCR approach (local, first page or two is enough to find a title or DOI)
- [ ] Feed the text to the existing detection and lookup
- [ ] Keep it optional, so `import` works without the OCR tool installed

# Dependencies
##### Depends on
-
##### Requires
-

# Links
##### Relevant Docs
- [status](../status.md)
