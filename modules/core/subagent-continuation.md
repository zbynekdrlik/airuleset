### Continuing a subagent

`SendMessage` reaches a subagent that is running or can be resumed, with its context intact, so it is the first choice. A dead agent does not answer: start a new one from durable state (branch, ticket, files) and put everything it needs into the prompt.

After a 429 limit try again at once; the printed reset time is only a hint, and your own working turn shows there is capacity. If the retry fails too, probe every 10–15 minutes and do other work meanwhile.

A `fork` inherits the whole conversation, including plans you have not carried out, so use it to continue the whole task and a fresh agent for one bounded side task. Don't explain this mechanics to the owner.
