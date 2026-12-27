# CoachOS pre-release checks

Use a staging database with synthetic Client A and Client B, each with an assigned coach, program, check-in, and billing event. Keep a separate browser session for each account. Use Stripe test mode and a staging R2 bucket.

## Permissions and row-level security

- [ ] Sign in as Client A. Load the roster, programs, check-ins, and billing through the database API. Expect Client A's records across all four tables.
- [ ] While signed in as Client A, use known IDs for Client B to attempt a read, insert, update, and delete where the table supports that operation. Expect an empty result or a permission error. Sign in as Client B and confirm the stored rows match the starting state.
- [ ] Create and update a check-in for Client A's own program. Try pairing Client A's ID with Client B's program ID. Expect a foreign key error and no extra row.
- [ ] As Coach A, create, update, and remove a program and check-in for Client A. Expect access to Client A's profile and billing history. Use Client B's IDs and confirm read and write attempts return no rows or fail.
- [ ] As a client or coach, try changing a profile's role or assignment and adding or deleting a billing event via the API. Expect permission errors. Repeat reads as an anonymous visitor and confirm no records return.

## Stripe webhook replay

- [ ] Deliver a signed Stripe test event, then resend the same event ID twice, including overlapping requests. Expect one billing row and one application of any database change tied to the event. Acknowledge a valid duplicate with a success response.
- [ ] Change the request body without updating its signature. Expect a rejection and no writes.
- [ ] Force the database transaction to fail after accepting a test event but before committing. Confirm the event was rolled back. Replay the original event and confirm the next attempt commits once. [Stripe webhook documentation](https://docs.stripe.com/webhooks)

## R2 upload recovery

- [ ] Start an upload, cut the network, then restore it. The form should retain the user's input, show a retry action, and list one attachment after retry.
- [ ] Try an expired upload URL. Confirm the form requests a new URL only after checking access and retries the same object key. Confirm the upload appears once after success.
- [ ] Force an R2 error and verify the form shows no completed attachment. Sign in as a different client and confirm they cannot request an upload URL for the first client's record. [Cloudflare R2 presigned URL documentation](https://developers.cloudflare.com/r2/api/s3/presigned-urls/)

## Weekly check-in form

- [ ] Submit a Monday date with completion values of 0 and 100 in separate weeks. Confirm the saved values after reload.
- [ ] Try a blank date, a non-Monday date, a blank completion value, and values of -1 and 101. Expect field errors and no new rows. Repeat the invalid requests through the database API and confirm that the database rejects them.
- [ ] Submit two check-ins for the same program and week. Expect one row and a message that points to the existing check-in.

## Mobile and desktop

- [ ] At 375 × 812 and 1440 × 900, open the coach roster, client program, check-in form, and billing history. Check for page-level horizontal scroll, clipped controls, and hidden error messages.
- [ ] On mobile, submit and retry a check-in with the keyboard open. On desktop, complete the form with the keyboard and check that focus reaches the error and retry controls.
