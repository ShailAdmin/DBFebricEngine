# Work through findings
Understand a problem, fix it, or decide that it is fine.

## Fix a finding
1. Open **Findings**. The most serious ones come first. Filter by platform or severity.
2. Open one. It says what should be true, why it matters, and how to fix it.
3. Each place where it was found has its own line, often with a command that is filled in. Look at a command before you run it. Words in capitals are for you to fill in.
4. Scan again. What is gone moves to **Fixed**.

Some findings in AWS have a button **Fix it from here**. See [Run fixes](15-fixes.md).

## Accept a risk
Sometimes a finding is fine as it is, such as a bucket that is meant to be public.

1. Tick the finding and press **Accept the risk**.
2. Write down why it is fine, and when to look at it again.
3. It no longer counts against your score. Your name and your reason are kept with it.

After the time you chose, it is open again by itself. To take it back earlier, open **Accepted**, tick it and press **Open again**.

## How serious is it
| Severity | What to do |
| --- | --- |
| Critical | Today. Somebody from outside could get in or read data now |
| High | This week |
| Medium | Plan it in the next weeks |
| Low | When you work on it anyway |

## When a check could not look
The page of the check says which permission is missing. For AWS, updating the stack with the newest template usually solves it.
