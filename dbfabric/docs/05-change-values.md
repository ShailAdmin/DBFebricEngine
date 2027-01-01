# Changes to values

Hide personal data, or tidy up values, while they are copied. The source is never changed.

This is part of a migration's settings, so you need a Maintainer or Admin role.

## Set it up

1. Open the migration and press **Change mapping**.
2. Select the table and go to **Changes to values**.
3. Press **Add a change**, choose the column, and choose what to do.
4. Press **Preview rows**. You see the first five rows before and after. Nothing is written.
5. Press **Save migration**. The change applies from the next run.

![Two changes to values: an email address is masked and a phone number keeps its last four digits](img/change-values.png)

## What you can choose

| Change | Example |
| --- | --- |
| `Mask with ***` | 9876543210 becomes `***3210` if you keep the last 4 |
| **Mask an email address** | `asha@example.com` becomes `a***@example.com` |
| **Scramble** | The value becomes 64 letters and digits. The same value always gives the same result |
| **Leave empty** | The target column gets no value |
| **Combine columns** | `{first_name} {last_name}` |
| **Replace values** | M becomes Male, F becomes Female |
| **Always write** | Every row gets the value you enter |
| **If empty, write** | Only rows without a value get it |
| **Trim spaces**, **Make upper case**, **Make lower case** | Tidies up text |
| **Keep only the year** | 1990-05-06 becomes 1990-01-01 |

## Which one to use

- **A test database made from real data:** mask names, emails and phone numbers, and keep only the year of birth dates.
- **Reports that count customers without knowing who they are:** scramble the customer number in every table. The rows can still be joined, because the same value always gives the same result.
- **Columns nobody needs:** untick them in the mapping instead. What isn't copied can't leak.

## Look after it

- Rows that were copied before you added a change keep their old values until they are copied again. Set the table to **Update or add** and run the migration. If the table copies only new or changed rows, press **Copy everything again** first.
- Scrambled values depend on a secret file on the server. If that file is lost, the same value gives a different result. A downloaded [backup](17-settings.md) holds it.
- When a column is added to the source, check whether it holds personal data before you add it to the mapping.
