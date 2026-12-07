# Email rendering correction

The delivery sanitizer previously discarded padding, margins, max-width and border styling. Premailer left pseudo-class CSS in style elements; stripping those tags exposed their CSS as text. The browser preview rendered raw CSS, hiding the mismatch.

Delivery now inlines supported structural selectors including nth-child, preserves explicitly allowed layout properties, and removes leftover style/script contents. External stylesheet/network fetching remains disabled. Authenticated previews use the same server renderer and remain sandboxed with blocked external requests. Preview failures are explicit rather than falling back to an inaccurate raw design. Existing prepared campaign HTML is rebuilt from the campaign step at submission, so queued messages benefit without queue deletion. Already sent messages cannot be changed.

Recipient clients can still differ in font metrics, dark mode, unsupported CSS and viewport size. Browser preview is not a pixel-perfect emulator of Gmail/Outlook. Preview personalization uses the sample contact; sequence-preview sends with only an email address keep missing contact fields blank.

Deploy backend before frontend: pull main, install requirements, run migrate/check, restart API/worker/beat using the existing graceful deployment procedure. No new migration or environment variable is needed for this fix. Then send one controlled email to verify in the recipient email client. Local regression tests inspect generated MIME/HTML; they do not claim a real inbox acceptance test.
