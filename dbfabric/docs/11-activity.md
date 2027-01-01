# Activity

See every migration run and every API call, newest first.

Everyone can open this section. There is nothing to set up.

## Migration runs

Each line shows when a run started, its result, how many rows were copied, how long it took, who started it, and the problem if there was one. Runs by a schedule say **Schedule**, with the number of the try after a failure.

Use the list at the top to see only **Runs with a problem** or what is **Running now**. Select a name to open the migration.

## API calls

Choose **API calls** to see who called what: the endpoint, the status, the number of records, the time it took, the name of the key and the address the call came from.

- **Failed calls** are ones where something went wrong on this side, such as a database that did not answer.
- **Refused calls** are ones where the caller did something wrong, such as sending no key or a wrong value.

## Use it to find a problem

1. **An application reports errors:** choose **API calls**, then **Refused calls** or **Failed calls**, and look for its key. The last column says what was wrong.
2. **Numbers in a report look old:** choose **Migration runs** and check when the last one finished.
3. **Something calls too often:** look for many lines with the same key, and set a limit for that [key](09-api-keys.md).

The app keeps the newest 20,000 calls. For who changed a setting, see the [audit log](16-audit-log.md).
