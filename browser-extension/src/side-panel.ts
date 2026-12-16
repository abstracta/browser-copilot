import browser from "webextension-polyfill"
import { BrowserMessage, ResizeSidebar, FlowStepExecution } from "./scripts/browser-message"
import { FlowExecutor } from "./scripts/flow"

function setSidebarIframeStyle(iframe: HTMLIFrameElement, height: string = "100%", position: "top" | "bottom" = "top") {
    let style = iframe.style
    style.height = height
    style.position = "fixed"
    
    style.top = ""
    style.bottom = ""

    if (position === "bottom") {
        style.bottom = "0px"
    } else {
        style.top = "0px"
    }

    style.right = "0px"
    style.zIndex = "2147483647"
    style.border = "0px"
}

function resize(size: number) {
    if (size > window.innerWidth) {
        size = window.innerWidth
    }
    // The width is set inline and as important so it wins over pages that define their own important iframe widths.
    // It needs setProperty because an assignment like style.width = "0px !important" is ignored by the browser.
    // Avoid moving it to a style element: some pages sync their head while navigating without a page load, which
    // removes the element and leaves the iframe visible with the default iframe width.
    iframe.style.setProperty("width", `${size}px`, "important")
    iframe.style.setProperty("min-width", `${size}px`, "important")
}

let iframe = document.createElement('iframe')
iframe.id="browser-copilot"
setSidebarIframeStyle(iframe)
resize(0)
iframe.allow = "clipboard-write; microphone"
iframe.src = browser.runtime.getURL("src/index.html")
document.body.appendChild(iframe)

browser.runtime.onMessage.addListener(async (m: any) => {
    let msg = BrowserMessage.fromJsonObject(m)
    if (msg instanceof ResizeSidebar) {
        resize(msg.size)
        msg.height && msg.position && setSidebarIframeStyle(iframe, msg.height, msg.position)
    } else if (msg instanceof FlowStepExecution) {
        return await new FlowExecutor(0).runStep(msg.step)
    }
})
