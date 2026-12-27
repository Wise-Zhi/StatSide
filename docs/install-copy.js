(() => {
  const button = document.getElementById("copy")
  const block = document.getElementById("snippet")
  if (!button || !block) return
  const original = button.textContent
  const zh = document.documentElement.lang.startsWith("zh")
  let timer
  button.hidden = false
  button.addEventListener("click", async () => {
    clearTimeout(timer)
    try {
      await navigator.clipboard.writeText(block.textContent)
      button.textContent = zh ? "已复制" : "Copied"
    } catch {
      const range = document.createRange()
      range.selectNodeContents(block)
      const selection = window.getSelection()
      selection.removeAllRanges()
      selection.addRange(range)
      button.textContent = zh ? "请按 Ctrl+C" : "Press Ctrl+C"
    }
    timer = setTimeout(() => { button.textContent = original }, 3000)
  })
})()
