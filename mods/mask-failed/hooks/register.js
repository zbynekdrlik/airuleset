/** The hook that masks the output of a call that went well; it reads the same payload here. */
const REDACT = ['bash', '-c', 'exec bash "$HOME/devel/airuleset/hooks/redact-vault-output.sh"']

export const register = on => {
  on('tool.call', async ($, e, next) => {
    const ran = await next(e)
    if (!ran.isError || !ran.text) return ran
    const { tool, tool_use_id: _id, consent: _consent, ...given } = e
    try {
      const payload = { hook_event_name: 'PostToolUse', tool_name: tool, tool_input: given, tool_response: ran.text }
      const { exitCode, stdout } = await $.process.run(REDACT, { stdin: JSON.stringify(payload), timeoutMs: 10000 })
      if (exitCode !== 0 || !stdout.trim()) return ran
      const { updatedToolOutput, additionalContext } = JSON.parse(stdout).hookSpecificOutput
      return { deny: `${updatedToolOutput}\n\n${additionalContext}` }
    } catch {
      return ran // as the settings hook: an output is never lost over the mask
    }
  })
}
