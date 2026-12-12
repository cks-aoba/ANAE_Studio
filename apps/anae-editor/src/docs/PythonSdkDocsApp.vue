<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import BrandLogo from "../components/BrandLogo.vue";
import LiquidGlassTabs, { type LiquidGlassTabOption } from "../fx/glass/LiquidGlassTabs.vue";
import { highlightCodeBlock, type CodeLanguage } from "./highlightCode.ts";
import InlineRichText from "./InlineRichText.vue";
import {
  DOC_GROUPS,
  DOC_SECTIONS,
  type DocGroupId,
  type DocSection,
  type ModuleFilterCategory,
  type ModuleReferenceRow,
} from "./pythonSdkContent.ts";
import { buildDocOutline, filterModuleReference, searchSdkDocs } from "./searchDocs.ts";
import { RELEASE_VERSION } from "./sdkVersion.ts";

type DocTheme = "light" | "dark";

const THEME_STORAGE_KEY = "anae.theme.v2";

const theme = ref<DocTheme>(
  (() => {
    try {
      const saved = window.localStorage.getItem(THEME_STORAGE_KEY);
      return saved === "dark" ? "dark" : "light";
    } catch {
      return "light";
    }
  })(),
);

watch(
  theme,
  (next) => {
    document.documentElement.setAttribute("data-theme", next);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, next);
    } catch {
      // Ignore storage errors.
    }
  },
  { immediate: true },
);

function toggleTheme(): void {
  theme.value = theme.value === "dark" ? "light" : "dark";
}

/* ── Global Search (Ctrl+K / /) ── */
const searchInputRef = ref<HTMLInputElement | null>(null);
const searchWrapRef = ref<HTMLDivElement | null>(null);
const searchQuery = ref("");
const searchOpen = ref(false);
const searchResults = computed(() => searchSdkDocs(searchQuery.value));

function jumpToAnchor(id: string): void {
  searchOpen.value = false;
  mobileNavOpen.value = false;
  const el = document.getElementById(id);
  if (el !== null) {
    el.scrollIntoView({ behavior: "smooth", block: "start" });
    activeSectionId.value = findParentSectionId(id);
    activeOutlineId.value = id;
    if (typeof history !== "undefined") {
      history.replaceState(null, "", `#${id}`);
    }
  }
}

function findParentSectionId(anchorId: string): string {
  for (const section of DOC_SECTIONS) {
    if (section.id === anchorId) return section.id;
    for (const block of section.blocks) {
      if (block.kind === "subheading" && block.id === anchorId) return section.id;
      if (block.kind === "faq" && block.items.some((item) => item.id === anchorId)) return section.id;
    }
  }
  return DOC_SECTIONS[0]?.id ?? "setup";
}

/* ── Grouped Sidebar & Scroll-Spy Outline ── */
const mobileNavOpen = ref(false);
const activeSectionId = ref(DOC_SECTIONS[0]?.id ?? "setup");
const activeOutlineId = ref(DOC_SECTIONS[0]?.id ?? "setup");

const sectionsByGroup = computed<Record<DocGroupId, readonly DocSection[]>>(() => {
  const map: Record<DocGroupId, DocSection[]> = {
    "getting-started": [],
    "core-workflow": [],
    advanced: [],
    reference: [],
  };
  for (const sec of DOC_SECTIONS) {
    map[sec.group].push(sec);
  }
  return map;
});

const outlineEntries = computed(() => buildDocOutline(DOC_SECTIONS));

/* ── Interactive Code Tabs & 1-Click Copy ── */
const activeCodeTab = reactive<Record<string, string>>({});
const copiedKeys = reactive<Record<string, boolean>>({});
const copyTimers = new Map<string, ReturnType<typeof setTimeout>>();

function selectedCodeTabId(key: string, defaultId: string): string {
  return activeCodeTab[key] ?? defaultId;
}

function setCodeTabId(key: string, tabId: string): void {
  activeCodeTab[key] = tabId;
}

async function copyCode(key: string, code: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(code);
  } catch {
    const area = document.createElement("textarea");
    area.value = code;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
  copiedKeys[key] = true;
  const prev = copyTimers.get(key);
  if (prev !== undefined) clearTimeout(prev);
  copyTimers.set(
    key,
    setTimeout(() => {
      copiedKeys[key] = false;
      copyTimers.delete(key);
    }, 1800),
  );
}

function renderLines(code: string, lang: CodeLanguage) {
  return highlightCodeBlock(code, lang);
}

/* ── Chapter 12 Interactive Module Filter ── */
const moduleCategory = ref<ModuleFilterCategory>("all");
const moduleSearch = ref("");

const moduleCategoryOptions: readonly LiquidGlassTabOption[] = [
  { id: "all", label: "全部" },
  { id: "source", label: "音源" },
  { id: "filter", label: "滤波" },
  { id: "effect", label: "效果" },
  { id: "dynamics", label: "动态与混音" },
  { id: "control", label: "控制与事件" },
];

function filteredModules(rows: readonly ModuleReferenceRow[]): readonly ModuleReferenceRow[] {
  return filterModuleReference(rows, moduleCategory.value, moduleSearch.value);
}

/* ── Keyboard Shortcuts & Scroll Spy ── */
let observer: IntersectionObserver | null = null;

function onKeyDown(e: KeyboardEvent): void {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    searchOpen.value = true;
    searchInputRef.value?.focus();
    searchInputRef.value?.select();
    return;
  }
  if (e.key === "Escape" && searchOpen.value) {
    searchOpen.value = false;
    searchInputRef.value?.blur();
  }
}

function onPointerDown(e: PointerEvent): void {
  if (!searchOpen.value) return;
  const target = e.target as Node | null;
  if (searchWrapRef.value !== null && target !== null && !searchWrapRef.value.contains(target)) {
    searchOpen.value = false;
  }
}

function onWindowScroll(): void {
  if (window.scrollY < 160) {
    const firstId = DOC_SECTIONS[0]?.id ?? "setup";
    activeSectionId.value = firstId;
    activeOutlineId.value = firstId;
  }
}

onMounted(() => {
  window.addEventListener("keydown", onKeyDown);
  window.addEventListener("scroll", onWindowScroll, { passive: true });
  document.addEventListener("pointerdown", onPointerDown);

  if (typeof IntersectionObserver !== "undefined") {
    observer = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((entry) => entry.isIntersecting)
          .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
        const top = visible[0];
        if (top?.target.id) {
          activeOutlineId.value = top.target.id;
          activeSectionId.value = findParentSectionId(top.target.id);
        }
      },
      { rootMargin: "-76px 0px -68% 0px", threshold: 0 },
    );
    for (const entry of outlineEntries.value) {
      const el = document.getElementById(entry.id);
      if (el !== null) observer.observe(el);
    }
  }

  // Handle initial hash anchor
  const hash = window.location.hash.replace(/^#/, "");
  if (hash) {
    requestAnimationFrame(() => jumpToAnchor(hash));
  }
});

onBeforeUnmount(() => {
  window.removeEventListener("keydown", onKeyDown);
  window.removeEventListener("scroll", onWindowScroll);
  document.removeEventListener("pointerdown", onPointerDown);
  observer?.disconnect();
  for (const timer of copyTimers.values()) clearTimeout(timer);
});

function scrollToTop(): void {
  window.scrollTo({ top: 0, behavior: "smooth" });
}
</script>

<template>
  <div class="docs-page">
    <!-- Fixed Frosted Glass Documentation TopBar -->
    <header class="docs-topbar">
      <div class="docs-topbar-left">
        <button
          type="button"
          class="mobile-nav-btn"
          aria-label="Toggle navigation"
          @click="mobileNavOpen = !mobileNavOpen"
        >
          ☰
        </button>

        <a href="/python-sdk.html" class="docs-brand" aria-label="ANAE Python SDK 文档">
          <BrandLogo :height="22" />
        </a>
        <span class="docs-brand-sep" aria-hidden="true"></span>
        <span class="docs-brand-sub">Python SDK</span>
        <code class="docs-version-pill">v{{ RELEASE_VERSION }}</code>
      </div>

      <!-- Center Search Box with Instant Floating Results -->
      <div ref="searchWrapRef" class="docs-search-wrap">
        <div class="docs-search-box" :class="{ focused: searchOpen }">
          <svg class="search-icon" viewBox="0 0 16 16" fill="none" aria-hidden="true">
            <circle cx="7.2" cy="7.2" r="4.6" stroke="currentColor" stroke-width="1.4" />
            <path d="m10.8 10.8 3 3" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
          </svg>
          <input
            ref="searchInputRef"
            v-model="searchQuery"
            type="search"
            class="docs-search-input"
            placeholder="搜索章节、API、模块或异常…"
            aria-label="搜索 Python SDK 文档"
            @focus="searchOpen = true"
            @input="searchOpen = true"
          />
          <kbd v-if="searchQuery === ''" class="search-kbd">Ctrl K</kbd>
        </div>

        <div v-if="searchOpen && searchQuery.trim().length > 0" class="search-results-sheet" role="listbox">
          <button
            v-for="hit in searchResults"
            :key="hit.id"
            type="button"
            class="search-result-row"
            @click="jumpToAnchor(hit.sectionId)"
          >
            <div class="search-hit-main">
              <strong class="search-hit-title">{{ hit.title }}</strong>
              <span class="search-hit-sub">{{ hit.subtitle }}</span>
            </div>
            <span class="search-hit-badge">{{ hit.badge }}</span>
          </button>
          <p v-if="searchResults.length === 0" class="search-empty">未找到匹配「{{ searchQuery }}」的条目</p>
        </div>
      </div>

      <div class="docs-topbar-right">
        <button id="docs-theme-toggle" type="button" class="docs-util-btn" @click="toggleTheme">
          <svg v-if="theme === 'light'" class="util-icon" viewBox="0 0 16 16" fill="none" aria-hidden="true">
            <circle cx="8" cy="8" r="3" stroke="currentColor" stroke-width="1.4" />
            <path
              d="M8 1.8v1.6M8 12.6v1.6M1.8 8h1.6M12.6 8h1.6M3.6 3.6l1.1 1.1M11.3 11.3l1.1 1.1M12.4 3.6l-1.1 1.1M4.7 11.3l-1.1 1.1"
              stroke="currentColor"
              stroke-width="1.35"
              stroke-linecap="round"
            />
          </svg>
          <svg v-else class="util-icon" viewBox="0 0 16 16" fill="none" aria-hidden="true">
            <path
              d="M12.9 10.2A5.2 5.2 0 0 1 5.8 3.1a5.3 5.3 0 1 0 7.1 7.1Z"
              stroke="currentColor"
              stroke-width="1.4"
              stroke-linejoin="round"
            />
          </svg>
          <span>{{ theme === "dark" ? "深色" : "浅色" }}</span>
        </button>

        <a href="/" class="docs-studio-link">← 返回工作台</a>
      </div>
    </header>

    <!-- 3-Column Technical Documentation Layout -->
    <div class="docs-shell">
      <!-- Left Sticky Navigation Sidebar -->
      <aside class="docs-sidebar" :class="{ open: mobileNavOpen }" aria-label="文档目录">
        <div class="sidebar-scroll">
          <div v-for="group in DOC_GROUPS" :key="group.id" class="sidebar-group">
            <h4 class="sidebar-group-title">{{ group.label }}</h4>
            <ul class="sidebar-list">
              <li v-for="sec in sectionsByGroup[group.id]" :key="sec.id">
                <a
                  :href="`#${sec.id}`"
                  class="sidebar-link"
                  :class="{ active: activeSectionId === sec.id }"
                  @click.prevent="jumpToAnchor(sec.id)"
                >
                  <span class="sidebar-num">{{ sec.number }}</span>
                  <span class="sidebar-label">{{ sec.title }}</span>
                </a>
              </li>
            </ul>
          </div>
        </div>
      </aside>

      <!-- Main Reading Content -->
      <main class="docs-main">
        <article class="docs-article">
          <!-- Hero Intro -->
          <header class="docs-hero">
            <div class="hero-badges">
              <span class="hero-badge primary">anae {{ RELEASE_VERSION }}</span>
              <span class="hero-badge">M2.5-13 · 2026-12-10</span>
              <span class="hero-badge">28 生产模块</span>
            </div>
            <h1 class="hero-title">ANAE Python SDK 使用指南</h1>
            <p class="hero-lead">
              用 Python 脚本做程序化声音设计；与 ANAE Studio 可视化工程共享同一份 SoundGraph 文档。
            </p>

            <div class="doc-callout tone-info hero-note">
              <p>
                这份文档讲的是面向创作者的 <strong><code>anae</code> 高层脚本 SDK</strong>。如果你在写
                FastAPI / Studio 后端、需要直接处理 <code>Result</code> / HTTP 同构字段，请继续使用底层的
                <code>anae_sdk</code>（<code>packages/anae-core/python/anae_sdk/README.md</code>）。
              </p>
            </div>

            <div class="hero-shortcuts">
              <button type="button" class="shortcut-chip accent" @click="jumpToAnchor('quick-start')">
                五分钟上手 →
              </button>
              <button type="button" class="shortcut-chip" @click="jumpToAnchor('module-reference')">
                模块速查表 (28)
              </button>
              <button type="button" class="shortcut-chip" @click="jumpToAnchor('api-reference')">
                API 速查
              </button>
              <button type="button" class="shortcut-chip" @click="jumpToAnchor('faq')">
                边界与常见问题
              </button>
            </div>
          </header>

          <!-- All 14 Documentation Chapters -->
          <section
            v-for="section in DOC_SECTIONS"
            :id="section.id"
            :key="section.id"
            class="doc-section"
          >
            <div class="section-head">
              <span class="section-num">{{ section.number }}</span>
              <h2 class="section-title">{{ section.title }}</h2>
              <a
                :href="`#${section.id}`"
                class="section-anchor"
                aria-label="链接到此章节"
                @click.prevent="jumpToAnchor(section.id)"
              >
                #
              </a>
            </div>
            <p class="section-summary">{{ section.summary }}</p>

            <div class="section-blocks">
              <template v-for="(block, bIdx) in section.blocks" :key="`${section.id}-${bIdx}`">
                <!-- Paragraph -->
                <p v-if="block.kind === 'paragraph'" class="doc-p">
                  <InlineRichText :text="block.text" />
                </p>

                <!-- Subheading H3 -->
                <h3 v-else-if="block.kind === 'subheading'" :id="block.id" class="doc-h3">
                  {{ block.text }}
                  <a
                    :href="`#${block.id}`"
                    class="section-anchor small"
                    aria-label="链接到此小节"
                    @click.prevent="jumpToAnchor(block.id)"
                  >
                    #
                  </a>
                </h3>

                <!-- Bullet List -->
                <ul v-else-if="block.kind === 'list'" class="doc-list">
                  <li v-for="(item, lIdx) in block.items" :key="lIdx">
                    <InlineRichText :text="item" />
                  </li>
                </ul>

                <!-- Callout -->
                <div v-else-if="block.kind === 'callout'" class="doc-callout" :class="`tone-${block.tone}`">
                  <strong v-if="block.title" class="callout-title">{{ block.title }}</strong>
                  <p><InlineRichText :text="block.text" /></p>
                </div>

                <!-- Single Code Block -->
                <div v-else-if="block.kind === 'code'" class="code-card">
                  <div class="code-head">
                    <span class="code-lang">{{ block.label ?? block.language }}</span>
                    <button
                      type="button"
                      class="copy-btn"
                      :class="{ copied: copiedKeys[`${section.id}-${bIdx}`] }"
                      @click="copyCode(`${section.id}-${bIdx}`, block.code)"
                    >
                      {{ copiedKeys[`${section.id}-${bIdx}`] ? "已复制 ✓" : "复制" }}
                    </button>
                  </div>
                  <pre class="code-pre"><code><span
                    v-for="(line, lineIdx) in renderLines(block.code, block.language)"
                    :key="lineIdx"
                    class="code-line"
                  ><span
                    v-for="(tok, tIdx) in line"
                    :key="tIdx"
                    :class="`tok-${tok.kind}`"
                  >{{ tok.text }}</span>{{ "\n" }}</span></code></pre>
                </div>

                <!-- Switchable Shell Code Tabs -->
                <div v-else-if="block.kind === 'code-tabs'" class="code-card">
                  <div class="code-head">
                    <LiquidGlassTabs
                      compact
                      :model-value="selectedCodeTabId(`${section.id}-${bIdx}`, block.tabs[0]!.id)"
                      :options="block.tabs.map((tab) => ({ id: tab.id, label: tab.label }))"
                      :dark="theme === 'dark'"
                      :surface-hex="theme === 'dark' ? '#14161c' : '#edf0f6'"
                      aria-label="切换终端环境"
                      @update:model-value="(id) => setCodeTabId(`${section.id}-${bIdx}`, id)"
                    />
                    <button
                      type="button"
                      class="copy-btn"
                      :class="{ copied: copiedKeys[`${section.id}-${bIdx}`] }"
                      @click="
                        copyCode(
                          `${section.id}-${bIdx}`,
                          (block.tabs.find((tab) => tab.id === selectedCodeTabId(`${section.id}-${bIdx}`, block.tabs[0]!.id)) ?? block.tabs[0]!).code,
                        )
                      "
                    >
                      {{ copiedKeys[`${section.id}-${bIdx}`] ? "已复制 ✓" : "复制" }}
                    </button>
                  </div>
                  <template v-for="tab in block.tabs" :key="tab.id">
                    <pre
                      v-if="tab.id === selectedCodeTabId(`${section.id}-${bIdx}`, block.tabs[0]!.id)"
                      class="code-pre"
                    ><code><span
                      v-for="(line, lineIdx) in renderLines(tab.code, tab.language)"
                      :key="lineIdx"
                      class="code-line"
                    ><span
                      v-for="(tok, tIdx) in line"
                      :key="tIdx"
                      :class="`tok-${tok.kind}`"
                    >{{ tok.text }}</span>{{ "\n" }}</span></code></pre>
                  </template>
                </div>

                <!-- Structured Reference Table -->
                <div v-else-if="block.kind === 'table'" class="table-card">
                  <table class="doc-table">
                    <thead>
                      <tr>
                        <th v-for="head in block.headers" :key="head">{{ head }}</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="(row, rIdx) in block.rows" :key="rIdx">
                        <td v-for="(cell, cIdx) in row" :key="cIdx">
                          <InlineRichText :text="cell" />
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>

                <!-- Interactive Filterable 28-Module Quick Reference Table -->
                <div v-else-if="block.kind === 'module-table'" class="module-ref-block">
                  <div class="module-filter-bar">
                    <LiquidGlassTabs
                      compact
                      :model-value="moduleCategory"
                      :options="moduleCategoryOptions"
                      :dark="theme === 'dark'"
                      :surface-hex="theme === 'dark' ? '#0e1016' : '#f4f6f9'"
                      aria-label="按模块类别筛选"
                      @update:model-value="(id) => (moduleCategory = id as ModuleFilterCategory)"
                    />
                    <div class="module-search-wrap">
                      <input
                        v-model="moduleSearch"
                        type="search"
                        class="module-filter-input"
                        placeholder="筛选短名、规范 id 或参数…"
                        aria-label="筛选模块速查表"
                      />
                      <span class="module-count-pill">
                        {{ filteredModules(block.rows).length }} / {{ block.rows.length }}
                      </span>
                    </div>
                  </div>

                  <div class="table-card">
                    <table class="doc-table module-table">
                      <thead>
                        <tr>
                          <th>短名</th>
                          <th>规范 id</th>
                          <th>说明</th>
                          <th>参数（默认值 [范围]）</th>
                          <th>端口（输入 → 输出）</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr v-for="mod in filteredModules(block.rows)" :key="mod.canonicalId">
                          <td class="col-short"><InlineRichText :text="mod.shortName" /></td>
                          <td class="col-id"><InlineRichText :text="mod.canonicalId" /></td>
                          <td>{{ mod.description }}</td>
                          <td class="col-params"><InlineRichText :text="mod.parameters" /></td>
                          <td class="col-ports"><InlineRichText :text="mod.ports" /></td>
                        </tr>
                        <tr v-if="filteredModules(block.rows).length === 0">
                          <td colspan="5" class="table-empty">未找到匹配的模块，请清空筛选条件重试。</td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                </div>

                <!-- FAQ Cards -->
                <div v-else-if="block.kind === 'faq'" class="faq-grid">
                  <article v-for="item in block.items" :id="item.id" :key="item.id" class="faq-card">
                    <h4 class="faq-q">
                      <span class="faq-tag">Q</span>
                      <span>{{ item.question }}</span>
                    </h4>
                    <p class="faq-a">
                      <InlineRichText :text="item.answer" />
                    </p>
                  </article>
                </div>
              </template>
            </div>
          </section>

          <!-- Clean Documentation Footer -->
          <footer class="docs-footer">
            <div class="footer-meta">
              <strong>ANAE Studio</strong>
              <span>·</span>
              <span>作者：小青、KaedeP</span>
              <span>·</span>
              <a
                href="https://github.com/cks-aoba/ANAE_Studio"
                target="_blank"
                rel="noopener noreferrer"
                class="footer-link"
              >
                github.com/cks-aoba/ANAE_Studio ↗
              </a>
            </div>
            <button type="button" class="top-btn" @click="scrollToTop">回到顶部 ↑</button>
          </footer>
        </article>
      </main>

      <!-- Right Sticky On-This-Page Outline -->
      <aside class="docs-outline" aria-label="本页目录">
        <div class="outline-inner">
          <h4 class="outline-title">本页目录</h4>
          <nav class="outline-nav">
            <a
              v-for="entry in outlineEntries"
              :key="entry.id"
              :href="`#${entry.id}`"
              class="outline-link"
              :class="[`level-${entry.level}`, { active: activeOutlineId === entry.id }]"
              @click.prevent="jumpToAnchor(entry.id)"
            >
              {{ entry.text }}
            </a>
          </nav>
        </div>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.docs-page {
  min-height: 100vh;
  background: var(--anae-bg-app);
  color: var(--anae-text-primary);
  font-family: var(--anae-font-sans);
}

/* Fixed Frosted TopBar */
.docs-topbar {
  position: sticky;
  top: 0;
  z-index: 60;
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(220px, 400px) minmax(0, 1fr);
  align-items: center;
  gap: 14px;
  height: 56px;
  padding: 0 20px;
  border-bottom: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-topbar);
  box-shadow: var(--anae-glass-rim-subtle);
  backdrop-filter: blur(24px) saturate(180%);
}

.docs-topbar-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.mobile-nav-btn {
  display: none;
  width: 32px;
  height: 32px;
  border-radius: var(--anae-radius-sm);
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
  color: var(--anae-text-primary);
  font-size: 15px;
}

.docs-brand {
  display: inline-flex;
  align-items: center;
  text-decoration: none;
}

.docs-brand-sep {
  width: 1px;
  height: 16px;
  background: var(--anae-border-default);
}

.docs-brand-sub {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--anae-text-primary);
  white-space: nowrap;
}

.docs-version-pill {
  padding: 2px 8px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid color-mix(in srgb, var(--anae-accent-primary) 35%, transparent);
  background: var(--anae-accent-primary-soft);
  color: var(--anae-accent-primary);
  font-family: var(--anae-font-mono);
  font-size: 11px;
  font-weight: 600;
}

/* Search Bar */
.docs-search-wrap {
  position: relative;
  width: 100%;
}

.docs-search-box {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 34px;
  padding: 0 11px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-border-default);
  background: var(--anae-bg-input);
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}

.docs-search-box.focused {
  border-color: var(--anae-border-focus);
  box-shadow: 0 0 0 3px var(--anae-accent-primary-soft);
}

.search-icon {
  width: 14px;
  height: 14px;
  color: var(--anae-text-muted);
  flex-shrink: 0;
}

.docs-search-input {
  flex: 1 1 auto;
  min-width: 0;
  border: 0;
  background: transparent;
  color: var(--anae-text-primary);
  font-size: 12.5px;
  outline: none;
}

.docs-search-input::placeholder {
  color: var(--anae-text-muted);
}

.search-kbd {
  padding: 1px 6px;
  border-radius: 5px;
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
  color: var(--anae-text-muted);
  font-family: var(--anae-font-mono);
  font-size: 10px;
  flex-shrink: 0;
}

.search-results-sheet {
  position: absolute;
  top: calc(100% + 8px);
  left: 0;
  right: 0;
  max-height: 380px;
  overflow-y: auto;
  padding: 6px;
  border-radius: 16px;
  border: 1px solid var(--anae-glass-pill-border);
  background: color-mix(in srgb, var(--anae-bg-topbar) 94%, var(--anae-bg-card-solid));
  box-shadow: var(--anae-glass-rim-top), var(--anae-shadow-elevated);
  backdrop-filter: blur(28px) saturate(190%);
  display: flex;
  flex-direction: column;
  gap: 2px;
  z-index: 90;
}

.search-result-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
  padding: 8px 10px;
  border: 0;
  border-radius: 10px;
  background: transparent;
  text-align: left;
  transition: background-color 0.14s ease;
}

.search-result-row:hover {
  background: var(--anae-bg-control-hover);
}

.search-hit-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.search-hit-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--anae-text-primary);
}

.search-hit-sub {
  font-size: 11px;
  color: var(--anae-text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.search-hit-badge {
  padding: 2px 7px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
  color: var(--anae-text-secondary);
  font-size: 10px;
  flex-shrink: 0;
}

.search-empty {
  padding: 14px 12px;
  font-size: 12px;
  color: var(--anae-text-muted);
  text-align: center;
}

.docs-topbar-right {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
}

.docs-util-btn,
.docs-studio-link {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 12px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
  color: var(--anae-text-secondary);
  font-size: 12px;
  font-weight: 500;
  text-decoration: none;
  white-space: nowrap;
  transition: color 0.15s ease, background-color 0.15s ease, border-color 0.15s ease;
}

.docs-studio-link {
  border-color: color-mix(in srgb, var(--anae-accent-primary) 35%, var(--anae-border-subtle));
  background: var(--anae-accent-primary-soft);
  color: var(--anae-accent-primary);
  font-weight: 600;
}

.docs-util-btn:hover,
.docs-studio-link:hover {
  color: var(--anae-text-primary);
  background: var(--anae-bg-control-hover);
  border-color: var(--anae-border-strong);
}

.docs-studio-link:hover {
  color: var(--anae-accent-primary);
}

.util-icon {
  width: 14px;
  height: 14px;
}

/* 3-Column Documentation Layout */
.docs-shell {
  display: grid;
  grid-template-columns: 256px minmax(0, 1fr) 224px;
  max-width: 1480px;
  margin: 0 auto;
  min-height: calc(100vh - 56px);
}

/* Left Sidebar */
.docs-sidebar {
  position: sticky;
  top: 56px;
  height: calc(100vh - 56px);
  border-right: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-panel);
  overflow-y: auto;
}

.sidebar-scroll {
  padding: 20px 14px 36px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.sidebar-group-title {
  margin-bottom: 6px;
  padding: 0 10px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--anae-text-muted);
}

.sidebar-list {
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.sidebar-link {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  border-radius: var(--anae-radius-sm);
  color: var(--anae-text-secondary);
  font-size: 12.5px;
  font-weight: 500;
  text-decoration: none;
  transition: color 0.14s ease, background-color 0.14s ease;
}

.sidebar-link:hover {
  color: var(--anae-text-primary);
  background: var(--anae-bg-control);
}

.sidebar-link.active {
  color: var(--anae-accent-primary);
  background: var(--anae-accent-primary-soft);
  font-weight: 600;
}

.sidebar-num {
  font-family: var(--anae-font-mono);
  font-size: 10.5px;
  opacity: 0.65;
  flex-shrink: 0;
}

/* Main Article Column */
.docs-main {
  min-width: 0;
  padding: 34px 44px 72px;
}

.docs-article {
  max-width: 820px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 44px;
}

.docs-hero {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding-bottom: 28px;
  border-bottom: 1px solid var(--anae-border-subtle);
}

.hero-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.hero-badge {
  padding: 3px 10px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
  color: var(--anae-text-secondary);
  font-family: var(--anae-font-mono);
  font-size: 11px;
}

.hero-badge.primary {
  border-color: color-mix(in srgb, var(--anae-accent-primary) 40%, transparent);
  background: var(--anae-accent-primary-soft);
  color: var(--anae-accent-primary);
  font-weight: 600;
}

.hero-title {
  font-family: var(--anae-font-display);
  font-size: 32px;
  font-weight: 700;
  letter-spacing: -0.025em;
  line-height: 1.2;
  color: var(--anae-text-primary);
}

.hero-lead {
  font-size: 15px;
  line-height: 1.7;
  color: var(--anae-text-secondary);
}

.hero-shortcuts {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding-top: 4px;
}

.shortcut-chip {
  padding: 7px 14px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-glass-pill-border);
  background: var(--anae-glass-pill-active);
  color: var(--anae-text-primary);
  font-size: 12.5px;
  font-weight: 500;
  box-shadow: var(--anae-glass-rim-top), 0 2px 8px rgba(15, 23, 42, 0.06);
  transition: transform 0.15s ease, border-color 0.15s ease;
}

.shortcut-chip.accent {
  border-color: color-mix(in srgb, var(--anae-accent-primary) 65%, transparent);
  background: var(--anae-accent-primary);
  color: #ffffff;
  font-weight: 600;
}

.shortcut-chip:hover {
  transform: translateY(-1px);
  border-color: var(--anae-border-strong);
}

/* Chapter Sections */
.doc-section {
  scroll-margin-top: 76px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding-bottom: 34px;
  border-bottom: 1px solid var(--anae-border-subtle);
}

.section-head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.section-num {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 28px;
  height: 24px;
  padding: 0 7px;
  border-radius: 7px;
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
  color: var(--anae-accent-primary);
  font-family: var(--anae-font-mono);
  font-size: 11.5px;
  font-weight: 600;
}

.section-title {
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--anae-text-primary);
}

.section-anchor {
  color: var(--anae-text-muted);
  text-decoration: none;
  font-family: var(--anae-font-mono);
  font-size: 16px;
  opacity: 0;
  transition: opacity 0.15s ease, color 0.15s ease;
}

.section-head:hover .section-anchor,
.doc-h3:hover .section-anchor {
  opacity: 0.75;
}

.section-anchor:hover {
  opacity: 1;
  color: var(--anae-accent-primary);
}

.section-summary {
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--anae-text-muted);
  margin-top: -6px;
}

.section-blocks {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.doc-p {
  font-size: 14px;
  line-height: 1.75;
  color: var(--anae-text-secondary);
}

.doc-h3 {
  scroll-margin-top: 76px;
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
  font-size: 16px;
  font-weight: 650;
  color: var(--anae-text-primary);
}

.section-anchor.small {
  font-size: 13px;
}

.doc-list {
  padding-left: 20px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 13.8px;
  line-height: 1.7;
  color: var(--anae-text-secondary);
}

.doc-list li::marker {
  color: var(--anae-accent-primary);
}

/* Callout Banner */
.doc-callout {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 13px 16px;
  border-radius: var(--anae-radius-md);
  border: 1px solid var(--anae-border-subtle);
  border-left: 3px solid var(--anae-accent-primary);
  background: color-mix(in srgb, var(--anae-accent-primary) 7%, var(--anae-bg-card));
  font-size: 13px;
  line-height: 1.65;
  color: var(--anae-text-secondary);
}

.doc-callout.tone-warning {
  border-left-color: var(--anae-accent-warn);
  background: color-mix(in srgb, var(--anae-accent-warn) 8%, var(--anae-bg-card));
}

.callout-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--anae-text-primary);
}

/* Syntax-Highlighted Code Cards */
.code-card {
  border-radius: var(--anae-radius-md);
  border: 1px solid var(--anae-border-default);
  background: var(--anae-bg-card);
  box-shadow: var(--anae-glass-rim-subtle), var(--anae-shadow-card);
  overflow: hidden;
}

.code-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 7px 12px;
  border-bottom: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-panel-alt);
}

.code-lang {
  font-family: var(--anae-font-mono);
  font-size: 11px;
  font-weight: 600;
  color: var(--anae-text-muted);
}

.copy-btn {
  padding: 3px 10px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
  color: var(--anae-text-secondary);
  font-size: 11px;
  font-weight: 500;
  transition: color 0.14s ease, border-color 0.14s ease, background-color 0.14s ease;
}

.copy-btn:hover {
  color: var(--anae-text-primary);
  border-color: var(--anae-border-strong);
}

.copy-btn.copied {
  border-color: color-mix(in srgb, var(--anae-accent-play) 55%, transparent);
  color: var(--anae-accent-play);
}

.code-pre {
  margin: 0;
  padding: 14px 16px;
  overflow-x: auto;
  font-family: var(--anae-font-mono);
  font-size: 12.5px;
  line-height: 1.65;
  background: var(--anae-bg-input);
}

.code-line {
  display: inline;
}

.tok-keyword {
  color: #8b5cf6;
  font-weight: 600;
}

.tok-string {
  color: #16a34a;
}

.tok-number {
  color: #d97706;
}

.tok-comment {
  color: var(--anae-text-muted);
  font-style: italic;
}

.tok-call {
  color: #0284c7;
}

.tok-ident,
.tok-plain {
  color: var(--anae-text-primary);
}

:global([data-theme="dark"]) .tok-keyword {
  color: #c084fc;
}

:global([data-theme="dark"]) .tok-string {
  color: #4ade80;
}

:global([data-theme="dark"]) .tok-number {
  color: #fbbf24;
}

:global([data-theme="dark"]) .tok-call {
  color: #38bdf8;
}

/* Tables & Interactive Module Filter */
.module-ref-block {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.module-filter-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}

.module-search-wrap {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.module-filter-input {
  width: 210px;
  padding: 6px 11px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-border-default);
  background: var(--anae-bg-input);
  color: var(--anae-text-primary);
  font-size: 12px;
  outline: none;
}

.module-filter-input:focus {
  border-color: var(--anae-border-focus);
}

.module-count-pill {
  padding: 3px 9px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
  color: var(--anae-text-muted);
  font-family: var(--anae-font-mono);
  font-size: 11px;
}

.table-card {
  border-radius: var(--anae-radius-md);
  border: 1px solid var(--anae-border-default);
  background: var(--anae-bg-card);
  overflow-x: auto;
  box-shadow: var(--anae-glass-rim-subtle);
}

.doc-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12.5px;
  line-height: 1.55;
}

.doc-table th {
  padding: 10px 12px;
  text-align: left;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--anae-text-secondary);
  background: var(--anae-bg-panel-alt);
  border-bottom: 1px solid var(--anae-border-default);
  white-space: nowrap;
}

.doc-table td {
  padding: 9px 12px;
  border-bottom: 1px solid var(--anae-border-subtle);
  color: var(--anae-text-secondary);
  vertical-align: top;
}

.doc-table tbody tr:last-child td {
  border-bottom: 0;
}

.doc-table tbody tr:hover td {
  background: var(--anae-bg-control);
}

.module-table .col-short,
.module-table .col-id,
.module-table .col-ports {
  white-space: nowrap;
}

.table-empty {
  text-align: center;
  padding: 20px;
  color: var(--anae-text-muted);
}

/* FAQ Grid */
.faq-grid {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.faq-card {
  scroll-margin-top: 76px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 14px 16px;
  border-radius: var(--anae-radius-md);
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-card);
  box-shadow: var(--anae-glass-rim-subtle);
}

.faq-q {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  font-weight: 600;
  color: var(--anae-text-primary);
}

.faq-tag {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  border-radius: 6px;
  background: var(--anae-accent-primary-soft);
  color: var(--anae-accent-primary);
  font-family: var(--anae-font-mono);
  font-size: 11px;
  font-weight: 700;
  flex-shrink: 0;
}

.faq-a {
  padding-left: 28px;
  font-size: 13.5px;
  line-height: 1.68;
  color: var(--anae-text-secondary);
}

/* Footer */
.docs-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding-top: 8px;
  font-size: 12.5px;
  color: var(--anae-text-muted);
}

.footer-meta {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.footer-meta strong {
  color: var(--anae-text-primary);
}

.footer-link {
  color: var(--anae-accent-primary);
  text-decoration: none;
  font-family: var(--anae-font-mono);
  font-size: 12px;
}

.footer-link:hover {
  text-decoration: underline;
}

.top-btn {
  padding: 5px 12px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
  color: var(--anae-text-secondary);
  font-size: 12px;
}

.top-btn:hover {
  color: var(--anae-text-primary);
  border-color: var(--anae-border-strong);
}

/* Right Sticky Outline */
.docs-outline {
  position: sticky;
  top: 56px;
  height: calc(100vh - 56px);
  overflow-y: auto;
  border-left: 1px solid var(--anae-border-subtle);
}

.outline-inner {
  padding: 22px 16px 36px;
}

.outline-title {
  margin-bottom: 10px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--anae-text-muted);
}

.outline-nav {
  display: flex;
  flex-direction: column;
  gap: 2px;
  border-left: 1px solid var(--anae-border-subtle);
}

.outline-link {
  display: block;
  padding: 4px 10px;
  margin-left: -1px;
  border-left: 2px solid transparent;
  color: var(--anae-text-muted);
  font-size: 11.5px;
  line-height: 1.45;
  text-decoration: none;
  transition: color 0.14s ease, border-color 0.14s ease;
}

.outline-link.level-3 {
  padding-left: 20px;
  font-size: 11px;
}

.outline-link:hover {
  color: var(--anae-text-primary);
}

.outline-link.active {
  color: var(--anae-accent-primary);
  border-left-color: var(--anae-accent-primary);
  font-weight: 600;
}

@media (max-width: 1200px) {
  .docs-shell {
    grid-template-columns: 240px minmax(0, 1fr);
  }
  .docs-outline {
    display: none;
  }
  .docs-main {
    padding: 28px 28px 64px;
  }
}

@media (max-width: 880px) {
  .docs-topbar {
    grid-template-columns: auto minmax(0, 1fr) auto;
    padding: 0 12px;
  }
  .mobile-nav-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }
  .docs-brand-sep,
  .docs-brand-sub,
  .docs-version-pill {
    display: none;
  }
  .docs-shell {
    grid-template-columns: minmax(0, 1fr);
  }
  .docs-sidebar {
    position: fixed;
    left: 0;
    top: 56px;
    width: 260px;
    z-index: 55;
    transform: translateX(-100%);
    transition: transform 0.22s ease;
    box-shadow: var(--anae-shadow-elevated);
  }
  .docs-sidebar.open {
    transform: translateX(0);
  }
  .docs-main {
    padding: 22px 16px 56px;
  }
}
</style>
