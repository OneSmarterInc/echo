import { useDeferredValue } from "react";

export function emailDocument(html: string, css = "") {
  const doc = new DOMParser().parseFromString(html, "text/html");
  doc
    .querySelectorAll(
      "script,iframe,object,embed,link,meta,base,form,input,button,svg,math",
    )
    .forEach((node) => node.remove());
  doc.querySelectorAll("*").forEach((node) => {
    [...node.attributes].forEach((attr) => {
      if (
        /^on/i.test(attr.name) ||
        ["href", "srcset", "action", "formaction", "srcdoc"].includes(attr.name)
      )
        node.removeAttribute(attr.name);
      if (
        attr.name === "src" &&
        !/^data:image\/(png|jpeg|gif|webp);base64,/i.test(attr.value)
      )
        node.removeAttribute(attr.name);
    });
  });
  return `<!doctype html><html><head><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src 'none'; form-action 'none'; base-uri 'none'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{margin:0;padding:24px;font:14px/1.7 Arial,sans-serif;color:#222;background:#fff;overflow-wrap:anywhere}*{box-sizing:border-box}img,table{max-width:100%}pre{white-space:pre-wrap}</style>${doc.head.innerHTML}<style>${css.replace(/<\/style/gi, "")}</style></head><body>${doc.body.innerHTML}</body></html>`;
}

export default function EmailPreview({
  html,
  css = "",
  title = "Email preview",
}: {
  html: string;
  css?: string;
  title?: string;
}) {
  const source = useDeferredValue(emailDocument(html, css));
  return (
    <iframe
      className="email-frame"
      title={title}
      sandbox=""
      referrerPolicy="no-referrer"
      srcDoc={source}
    />
  );
}
