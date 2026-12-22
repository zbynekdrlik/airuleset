---
paths:
  - "**/migrations/**"
  - "**/*migration*"
  - "**/*.sql"
---

### Database migrations

A project deployed on any machine with real data is a production project. A database that only CI uses does not count. When in doubt, treat it as production: an extra migration file costs nothing, lost data cannot be recovered.

- **Production:** change the schema only with a new incremental migration (`ALTER TABLE ADD COLUMN`, `CREATE TABLE IF NOT EXISTS`). Do not edit a migration that has already run, and do not drop or recreate a table with user data.
- Write the migration so that it can run twice (check whether the column or table exists), register it in the migration runner, and let the server migrate at startup.
- **Before any real data exists:** editing the initial migration or recreating the database is fine.
