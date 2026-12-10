### Database Migration Policy → auto-loads full detail on migration/`.sql` files (`rules/database-migrations.md`)

If a project has users or production data, use incremental migrations. Don't edit or replace a migration that has already run on production, and don't drop/recreate a table containing user data — the data is not recoverable. Pre-production (no real data): editing the initial migration directly is fine. When in doubt, use an incremental migration — its cost is zero next to losing production data.
