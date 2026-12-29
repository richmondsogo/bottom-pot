import fs from "node:fs"
import path from "node:path"
import { fileURLToPath, URL } from "node:url"
import react from "@vitejs/plugin-react"
import tailwindcss from "@tailwindcss/vite"
import { defineConfig, loadEnv, type Plugin } from "vite"
import {
  PRERENDERED_SUBROUTES,
  buildRobotsTxt,
  buildSitemapXml,
  injectRouteMetadata,
  resolveSiteOrigin,
} from "./src/lib/routeMetadata.ts"

export function routeMetadataPlugin(siteOrigin: string): Plugin {
  return {
    name: "bottom-pot-route-metadata",
    transformIndexHtml(html) {
      return injectRouteMetadata(html, "home", siteOrigin)
    },
    writeBundle(options) {
      const outDir = options.dir
        ? path.resolve(options.dir)
        : fileURLToPath(new URL("./dist", import.meta.url))
      const rootHtmlPath = path.join(outDir, "index.html")
      if (!fs.existsSync(rootHtmlPath)) {
        return
      }
      const rootHtml = fs.readFileSync(rootHtmlPath, "utf-8")
      const vercelSpaRouting = process.env.VERCEL_SPA_ROUTING === "1"

      // Always write hidden /_spa/*.html shells so Vercel rewrites run before static files
      // (preventing dist/index.html, dist/<slug>/index.html, robots.txt, and sitemap.xml from
      // shadowing FastAPI AI-crawler, Markdown, robots.txt, and sharded sitemap rewrites).
      const spaDir = path.join(outDir, "_spa")
      fs.mkdirSync(spaDir, { recursive: true })
      fs.writeFileSync(path.join(spaDir, "home.html"), rootHtml, "utf-8")

      for (const { slug, route } of PRERENDERED_SUBROUTES) {
        const routeHtml = injectRouteMetadata(rootHtml, route, siteOrigin)
        fs.writeFileSync(path.join(spaDir, `${slug}.html`), routeHtml, "utf-8")
        if (!vercelSpaRouting) {
          const routeDir = path.join(outDir, slug)
          fs.mkdirSync(routeDir, { recursive: true })
          fs.writeFileSync(path.join(routeDir, "index.html"), routeHtml, "utf-8")
        }
      }

      const notFoundHtml = injectRouteMetadata(rootHtml, "not_found", siteOrigin)
      fs.writeFileSync(path.join(spaDir, "not-found.html"), notFoundHtml, "utf-8")
      fs.writeFileSync(path.join(outDir, "404.html"), notFoundHtml, "utf-8")

      if (vercelSpaRouting) {
        // Remove root index.html + static robots.txt/sitemap.xml so Vercel evaluates rewrites first
        fs.rmSync(rootHtmlPath, { force: true })
        fs.rmSync(path.join(outDir, "robots.txt"), { force: true })
        fs.rmSync(path.join(outDir, "sitemap.xml"), { force: true })
      } else {
        fs.writeFileSync(path.join(outDir, "robots.txt"), buildRobotsTxt(siteOrigin), "utf-8")
        fs.writeFileSync(path.join(outDir, "sitemap.xml"), buildSitemapXml(siteOrigin), "utf-8")
      }
    },
  }
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "")
  const siteOrigin = resolveSiteOrigin({
    VITE_SITE_URL: env.VITE_SITE_URL || process.env.VITE_SITE_URL,
    VERCEL_PROJECT_PRODUCTION_URL: process.env.VERCEL_PROJECT_PRODUCTION_URL,
  })

  return {
    plugins: [react(), tailwindcss(), routeMetadataPlugin(siteOrigin)],
    resolve: {
      alias: {
        "@": fileURLToPath(new URL("./src", import.meta.url)),
      },
    },
    server: {
      port: 5173,
      proxy: {
        "/search": {
          target: "http://127.0.0.1:8000",
          bypass: (req) => {
            if (req.headers.accept?.includes("text/html")) {
              return "/index.html"
            }
          },
        },
        "/api": "http://127.0.0.1:8000",
        "/health": "http://127.0.0.1:8000",
        "/subscribe": "http://127.0.0.1:8000",
      },
    },
  }
})
