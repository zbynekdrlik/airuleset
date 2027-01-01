/** The hook that masks the output of a call that went well; it reads the same payload here. */
const REDACT = ['bash', '-c', 'exec bash "$HOME/devel/airuleset/hooks/redact-vault-output.sh"']

/** `text` without its credentials, and the sentence that says so. */
const masked = async ($, tool_name, tool_input, text) => {
  try {
    const payload = { hook_event_name: 'PostToolUse', tool_name, tool_input, tool_response: text }
    const { exitCode, stdout } = await $.process.run(REDACT, { stdin: JSON.stringify(payload), timeoutMs: 10000 })
    if (exitCode !== 0) throw new Error(`exit ${exitCode}`)
    if (!stdout.trim()) return [text]
    const { updatedToolOutput, additionalContext } = JSON.parse(stdout).hookSpecificOutput
    return [updatedToolOutput, additionalContext]
  } catch (error) {
    $.ui.log(`mask-failed: this output was not checked for credentials (${String(error.message).slice(0, 80)})`)
    return [text]
  }
}

export const register = on => {
  const calls = new Map() // what was asked, by the id its result will carry
  on('tool.call', ($, e, next) => {
    const { tool, tool_use_id, consent: _consent, ...given } = e
    if (calls.size > 500) calls.clear()
    calls.set(tool_use_id, given)
    return next(e)
  })

  // A row on its way into the conversation and into its record. What a person or
  // another session wrote passes as it is.
  on('session.append', { door: ['tool-result', 'delivery', 'prompt', 'queue'] }, async ($, e, next) => {
    const isNotice = e.door === 'queue'
      ? e.message.content.some(b => b.text?.startsWith('<task-notification>'))
      : e.origin.kind === 'task-notification' // within a turn a delivery, between turns a prompt
    if (e.door !== 'tool-result' && !isNotice) return next(e)
    const tool = e.door === 'tool-result' ? e.origin.tool : 'Monitor'
    const content = []
    for (const block of e.message.content) {
      const given = calls.get(block.tool_use_id) ?? {}
      calls.delete(block.tool_use_id)
      const isFailed = block.type === 'tool_result' && block.is_error
      if (!isFailed && (block.type !== 'text' || e.door === 'tool-result')) {
        content.push(block)
        continue
      }
      const key = isFailed ? 'content' : 'text'
      const parts = typeof block[key] === 'string' ? [{ type: 'text', text: block[key] }] : (block[key] ?? [])
      const notes = []
      const clean = []
      for (const part of parts) {
        const [text, note] = part.type === 'text' ? await masked($, tool, given, part.text) : []
        clean.push(text === undefined || text === part.text ? part : { ...part, text })
        if (note && e.door !== 'queue') notes.push(note)
      }
      const tail = notes.length ? `\n\n${notes[0]}` : ''
      if (clean.every((part, i) => part === parts[i])) content.push(block)
      else if (typeof block[key] === 'string') content.push({ ...block, [key]: clean[0].text + tail })
      else content.push({ ...block, [key]: tail ? [...clean, { type: 'text', text: tail.trim() }] : clean })
    }
    return next(content.every((block, i) => block === e.message.content[i]) ? e : { ...e, message: { ...e.message, content } })
  })
}
