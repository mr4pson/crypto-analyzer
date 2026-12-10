# data-access

This library was generated with [Nx](https://nx.dev).

## Running unit tests

Run `yarn nx test data-access` to execute the unit tests via [Vitest](https://vitest.dev/).

Set `MYSQL_INTEGRATION_URL` to the connection URL of a local MySQL test database and run
`yarn nx test data-access --skipNxCache` to include the repository integration test.
It applies pending migrations and rolls back the test rows.
