### Database migrations

Once a project has real data, change the schema only with a new incremental migration. Never edit a migration that ran in production or recreate a table with user data. Details: `rules/database-migrations.md`.
