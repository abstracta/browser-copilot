<script lang="ts" setup>
import { computed, nextTick, ref, onMounted, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import MarkdownIt from 'markdown-it'
import hljs from 'highlight.js'
import 'highlight.js/styles/base16/gigavolt.min.css'
import MarkdownItPlantuml from 'markdown-it-plantuml'
import { ExclamationCircleIcon, CircleFilledIcon, AlertCircleFilledIcon } from 'vue-tabler-icons'
import NewPromptButton from './NewPromptButton.vue'
import CopyButton from './CopyButton.vue'
import ToastAction from './ToastAction.vue'
import ToastMessage from './ToastMessage.vue'
import { isFileLink, validateLink, openFileLink, openExtensionSettings, fileUrlToPath, type FileOpenResult } from '../scripts/file-links'
import * as echarts from 'echarts'
import moment from 'moment'

const props = defineProps<{ text: string, file: Record<string, string>, isUser: boolean, isComplete: boolean, isSuccess: boolean, agentLogo: string, agentName: string, agentId: string }>()
const { t } = useI18n()
const toast = useToast()
const renderedMsg = computed(() => props.isUser ? props.text.replaceAll('\n', '<br/>') : renderMarkDown(props.text))
const messageElement = ref<HTMLElement | null>(null);
const resizeObserver: ResizeObserver = new ResizeObserver(onResize)
var chart: any;
var prevWidth: number = 0;

function renderMarkDown(text: string) {
  let md = new MarkdownIt({
    highlight: (code: string, lang: string) => {
      let ret = code
      if (lang && hljs.getLanguage(lang)) {
        try {
          ret = hljs.highlight(code, { language: lang }).value
        } catch (__) { }
      }
      return '<pre><code class="hljs">' + ret + '</code></pre>'
    }
  })
  md.validateLink = validateLink
  useTargetBlankLinks(md)
  skipFileImages(md)
  useEcharts(md)
  md.use(MarkdownItPlantuml)
  return md.render(text)
}

function useTargetBlankLinks(md: MarkdownIt) {
  let defaultRender = md.renderer.rules.link_open || function (tokens, idx, options, env, self) {
    return self.renderToken(tokens, idx, options)
  }
  md.renderer.rules.link_open = function (tokens, idx, options, env, self) {
    const token = tokens[idx]
    if (isFileLink(token.attrGet('href') ?? '')) {
      // the browser blocks file: links in extension pages, so onMessageClick opens them
      token.attrSet('data-file-link', '1')
    } else {
      token.attrSet('target', '_blank')
    }
    return defaultRender(tokens, idx, options, env, self)
  }
}

// An image with a file: source would be loaded as soon as the message renders (on Windows, a network path even
// triggers a request to that server), so only its alt text is shown: file: URLs open only when the user clicks a link.
function skipFileImages(md: MarkdownIt) {
  const defaultRender = md.renderer.rules.image!
  md.renderer.rules.image = function (tokens, idx, options, env, self) {
    const token = tokens[idx]
    if (isFileLink(token.attrGet('src') ?? '')) {
      return md.utils.escapeHtml(self.renderInlineAsText(token.children ?? [], options, env))
    }
    return defaultRender(tokens, idx, options, env, self)
  }
}

// handles both click and auxclick, since the middle button only fires auxclick
async function onMessageClick(event: MouseEvent) {
  const link = event.target instanceof Element ? event.target.closest('a[data-file-link]') : null
  if (!link || event.button > 1) {
    return
  }
  event.preventDefault()
  const url = link.getAttribute('href') ?? ''
  // like the browser does with links, the middle button or Ctrl/Cmd open the tab in the background
  const background = event.button === 1 || event.ctrlKey || event.metaKey
  const result = await openFileLink(url, !background)
  if (!result.ok) {
    showFileOpenProblem(result, url)
  }
}

function showFileOpenProblem(result: Exclude<FileOpenResult, { ok: true }>, url: string) {
  const options = { icon: AlertCircleFilledIcon, timeout: 15000 }
  if (result.reason === 'no-access') {
    toast.error({
      component: ToastAction,
      props: { message: t('fileAccessRequired'), actionLabel: t('openSettings') },
      listeners: { action: () => openExtensionSettings().catch(e => console.warn('Problem opening extension settings', e)) }
    }, options)
  } else if (result.reason === 'reload-required') {
    toast.error({ component: ToastMessage, props: { message: t('reloadRequired') } }, options)
  } else if (result.reason === 'external-host') {
    // no copy path action: opening the path in the file explorer would also send the user's credentials to that server
    toast.error({ component: ToastMessage, props: { message: t('fileHostBlocked') } }, options)
  } else {
    console.warn('Problem opening file link', url, result.detail)
    const path = fileUrlToPath(url)
    toast.error({
      component: ToastAction,
      props: { message: t('fileOpenError'), actionLabel: t('copyPath'), detail: path },
      listeners: { action: () => navigator.clipboard.writeText(path).catch(e => console.warn('Problem copying file path', e)) }
    }, options)
  }
}

function useEcharts(md: MarkdownIt) {
  const defaultRender = md.renderer.rules.fence || function (tokens, idx, options, env, self) {
    return self.renderToken(tokens, idx, options);
  };
  md.renderer.rules.fence = function (tokens, idx, options, env, self) {
    const token = tokens[idx];
    const code = token.content.trim();
    if (token.info === 'echarts') {
      nextTick().then(() => {
        const container = messageElement.value!;
        const chartDiv = container.querySelector('.echarts');
        const chartData = container.querySelector('.echarts-data');
        if (chartDiv && chartData) {
          chart = echarts.init(chartDiv as HTMLDivElement);
          const options = JSON.parse(chartData.textContent || '');
          solveEchartsFormatter(options.xAxis.axisLabel);
          solveEchartsFormatter(options.xAxis.axisPointer.label);
          chart.setOption(options);
        }
      });
      return `<div class="echarts" style="width: 100%; height: 200px;"></div><div class="echarts-data" style='display:none'>${code}</div>`;
    }
    return defaultRender(tokens, idx, options, env, self);
  };
}

function solveEchartsFormatter(obj: any) {
  if (obj && obj.formatter) {
    if (obj.formatter.name === 'formatEpoch') {
      obj.formatter = formatEpoch(obj.formatter)
    }
  }
}

function formatEpoch(config: any): (value: any) => string {
  return (value: any) => {
    if (typeof value === 'object') {
      value = value.value;
    }
    const time = moment(parseInt(value))
    return time.format(config.format);
  }
}

function onResize() {
  if (messageElement.value!.scrollWidth != prevWidth && chart) {
    prevWidth = messageElement.value!.scrollWidth;
    chart.resize();
  }
}

onMounted(() => {
  if (messageElement.value) {
    resizeObserver.observe(messageElement.value)
  }
})

onBeforeUnmount(() => {
  if (messageElement.value) {
    resizeObserver.unobserve(messageElement.value)
  }
})
</script>

<template>
  <div class="flex flex-col mb-1 p-1 min-w-7" :class="!isSuccess ? ['border-red-500', 'border-b'] : []">
    <div class="flex items-center flex-row">
      <template v-if="isUser">
        <circle-filled-icon class="text-violet-600" />
      </template>
      <template v-else-if="!isUser && isSuccess">
        <img :src="agentLogo" class="w-5 mr-1 rounded-full" />
      </template>
      <template v-else>
        <exclamation-circle-icon class="text-red-600" />
      </template>

      <span class="text-base">{{ isUser ? t('you') : agentName }}</span>
      <div class="flex-auto flex justify-end">
        <CopyButton v-if="!isUser && text" :text="text" :html="renderedMsg" />
        <NewPromptButton v-if="isUser && text" :is-large-icon="false" :text="text" :agent-id="agentId" />
      </div>
    </div>
    <div class="mt-2 ml-8 mr-2">
      <div>
        <template v-if="file.data">
          <audio controls>
            <source :src="file.url" type="audio/webm">
          </audio>
        </template>
        <template v-if="text">
          <div v-html="renderedMsg" ref="messageElement" @click="onMessageClick" @auxclick="onMessageClick"
            class="flex flex-col text-sm font-light leading-tight gap-2 rendered-msg" />
        </template>
      </div>
      <div class="ml-3 dot-pulse" v-if="!isComplete" />
    </div>
  </div>
</template>
<style lang="scss">
@use 'three-dots' with ($dot-width: 5px,
  $dot-height: 5px,
  $dot-color: var(--accent-color));

.rendered-msg pre {
  padding: 15px;
  background: #202126;
  border-radius: 8px;
  text-wrap: wrap;
}

// Fix: Inadequate gap between code blocks within list items.
.rendered-msg li pre {
  margin-bottom: 10px;
}

.rendered-msg pre {
  box-shadow: var(--shadow);
}

.rendered-msg pre code.hljs {
  padding: 0px;
}

div a {
  color: var(--accent-color);
  text-decoration: none;
}

.rendered-msg table {
  width: 100%;
  box-shadow: var(--shadow);
}

.rendered-msg thead tr {
  background-color: #ece6f5;
}

.rendered-msg th,
.rendered-msg td {
  padding: var(--half-spacing);
  border: var(--border);
}

.rendered-msg tbody tr:hover {
  background-color: #f1f1f1;
}

.echarts {
  box-shadow: var(--shadow);
  border-radius: var(--spacing);
  width: 100%;
  padding: var(--half-spacing);
}

.rendered-msg>img {
  box-shadow: var(--shadow);
  border-radius: var(--spacing);
  width: fit-content;
}
</style>

<i18n>
{
  "en": {
    "you": "You",
    "fileAccessRequired": "To open network documents, enable **Allow access to file URLs** in the extension settings.",
    "openSettings": "Open settings",
    "fileOpenError": "The file could not be opened. Copy the path and paste it in your file explorer.",
    "copyPath": "Copy path",
    "reloadRequired": "The extension was restarted. Reload the page to open this file.",
    "fileHostBlocked": "This file was not opened because it is on a server that may be outside your network."
  },
  "es": {
    "you": "Tú",
    "fileAccessRequired": "Para abrir documentos de la red, activa **Permitir el acceso a las URL del archivo** en la configuración de la extensión.",
    "openSettings": "Abrir configuración",
    "fileOpenError": "No se pudo abrir el archivo. Copia la ruta y pégala en el explorador de archivos.",
    "copyPath": "Copiar ruta",
    "reloadRequired": "La extensión se reinició. Recarga la página para abrir este archivo.",
    "fileHostBlocked": "No se abrió el archivo porque está en un servidor que puede estar fuera de tu red."
  }
}
</i18n>
