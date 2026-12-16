# Resume templates

## Portable data

Version 1 is a closed JSON object. All fields are required. The editor exports only this object.

- `version` is integer 1. `layout` is single or two-column.
- `body` and `display` select sans (Arimo), system (Inter), serif (Gelasio) or mono (Cousine): fonts carried in `templates/fonts/` with their licences and embedded in the document, so no installed font decides layout. `size` is 9–12 pt in tenths, `nameSize` is 16–30 whole points. `spacing` is compact, normal or roomy.
- `ink` and `accent` are six-digit hex colours with at least 4.5 to 1 contrast on white. `rules`, `caps` and `markers` are booleans.
- `order` is a permutation of summary, competencies, experience, projects, skills and education. `hidden` and `sidebar` are unique subsets. Keep at least one visible section. Each column follows the same order. Single column ignores sidebar assignments.
- `image` is off, square or circle. The local picture stays separate. Accept a bounded PNG and crop it to a fixed square in the header.

## Pick editor

Start with Classic. Offer distinct presets, labelled controls and a continuous preview of the saved resume next to the settings. Change order with keyboard-accessible buttons. Warn about ATS parsing for columns and pictures. Keep the current choice while reviewing a shared design. Apply or cancel explicitly. A local file or an explicit browser request for public raw JSON supplies at most 16 KiB. Restrict the request to HTTPS, omit credentials and referrer, refuse redirects and abort after eight seconds. No sharing service or template storage.

## Rendering

The gated preview and PDF export validate the same settings and use the same escaped Classic blocks. Check draft citations against the original profile and check the final lines against the deny list. Layout can only group whole sections. Send the preview as structured nodes and trusted renderer styles to an isolated shadow tree. Print with the existing local browser and measure with exactly the selected settings and picture. Enforce the page cap on the final PDF. Keep cover notes separate.
