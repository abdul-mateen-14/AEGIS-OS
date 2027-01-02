-- One-time backfill for identities.username: accounts whose browser row
-- lost (or never got) a username. Derive from the email local-part, but ONLY
-- when the sanitized form is already a valid username (a-z 0-9 _ -, 3-24
-- chars) and no OTHER account already carries it. Every other row stays
-- NULL and is backfilled lazily in code (derived at login / first identity
-- write by usernameFor → deriveUsernameBase, collision-suffixed).
UPDATE identities SET
  username = lower(substr(email, 1, instr(email, '@') - 1))
WHERE username IS NULL
  AND email IS NOT NULL
  AND instr(email, '@') > 1
  AND lower(substr(email, 1, instr(email, '@') - 1)) NOT GLOB '*[^a-z0-9_-]*'
  AND length(lower(substr(email, 1, instr(email, '@') - 1))) BETWEEN 3 AND 24
  AND NOT EXISTS (
    SELECT 1 FROM identities AS other
    WHERE other.username = lower(substr(email, 1, instr(email, '@') - 1))
      AND other.user_id != identities.user_id
  );
