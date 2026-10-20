<script setup lang="ts">
import { computed } from 'vue'
import MarkdownIt from 'markdown-it'
import texmath from 'markdown-it-texmath'
import katex from 'katex'
import 'katex/dist/katex.min.css'
const props = defineProps<{ text: string }>()
const parser = new MarkdownIt({ html: false, linkify: false, breaks: true }).use(texmath, { engine: katex, delimiters: 'dollars', katexOptions: { trust: false, strict: 'ignore', throwOnError: false, maxExpand: 1000, maxSize: 20, output: 'htmlAndMathml' } })
parser.renderer.rules.image = (tokens, index) => parser.utils.escapeHtml(`[Imagen omitida: ${tokens[index].content}]`)
const renderLink = parser.renderer.rules.link_open || ((tokens, index, options, _env, renderer) => renderer.renderToken(tokens, index, options))
parser.renderer.rules.link_open = (tokens, index, options, env, renderer) => {
  tokens[index].attrSet('target', '_blank'); tokens[index].attrSet('rel', 'noopener noreferrer'); tokens[index].attrSet('aria-label', 'Enlace externo (abre otra pestaña)')
  return renderLink(tokens, index, options, env, renderer)
}
const html = computed(() => parser.render(props.text))
</script>
<!-- Only the HTML-disabled Markdown renderer and untrusted-mode KaTeX produce this HTML. -->
<template><div class="markdown" v-html="html"></div></template>
