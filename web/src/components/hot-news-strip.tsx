"use client";

import { useEffect, useState } from "react";
import { ArrowUpRight, Flame, Loader2, RefreshCw } from "lucide-react";
import {
  fetchHotNews,
  refreshHotNews,
  type HotNewsFeed,
  type HotNewsItem,
} from "@/lib/api-client";

const PLATFORM_TABS: { id: string; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "xiaohongshu", label: "小红书" },
  { id: "douyin", label: "抖音" },
  { id: "weibo", label: "微博" },
  { id: "toutiao", label: "今日头条" },
  { id: "zhihu", label: "知乎" },
  { id: "kuaishou", label: "快手" },
  { id: "web_news", label: "全网新闻" },
];

export interface HotNewsStripProps {
  apiConnected: boolean;
  selectedNewsId?: string;
  onSelectNews: (item: HotNewsItem) => void;
  onNotify?: (message: string) => void;
}

export function HotNewsStrip({
  apiConnected,
  selectedNewsId,
  onSelectNews,
  onNotify,
}: HotNewsStripProps) {
  const [feed, setFeed] = useState<HotNewsFeed | null>(null);
  const [platform, setPlatform] = useState<string>("all");
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => {
    if (!apiConnected) return;
    let active = true;
    setLoading(true);
    fetchHotNews()
      .then(data => {
        if (active) setFeed(data);
      })
      .catch(() => {
        // 静默兜底，避免影响正常写稿首页
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [apiConnected]);

  async function handleRefresh() {
    if (!apiConnected || refreshing) return;
    setRefreshing(true);
    try {
      const next = await refreshHotNews();
      setFeed(next);
      onNotify?.(next.items.length ? `已更新 ${next.items.length} 条全网今日热点` : (next.notice || "暂无新热点"));
    } catch (err) {
      onNotify?.(err instanceof Error ? err.message : "刷新今日热点失败");
    } finally {
      setRefreshing(false);
    }
  }

  if (!apiConnected) return null;

  const items = feed?.items ?? [];
  const availablePlatformIds = new Set(items.map(it => it.platform || "web_news"));
  const visibleTabs = PLATFORM_TABS.filter(tab => tab.id === "all" || availablePlatformIds.has(tab.id));
  const activePlatform = visibleTabs.some(t => t.id === platform) ? platform : "all";
  const filtered = activePlatform === "all"
    ? items
    : items.filter(item => (item.platform || "web_news") === activePlatform);

  return (
    <section className="wb-hot-news" aria-label="全网今日热点">
      <header className="wb-hot-news-head">
        <div className="wb-hot-news-title">
          <Flame size={15} aria-hidden="true" />
          <h2>今日热点</h2>
          {feed?.date && <span className="wb-hot-news-date">{feed.date}</span>}
        </div>
        <div className="wb-hot-news-tools">
          <div className="wb-hot-news-tabs" role="tablist" aria-label="热点平台筛选">
            {visibleTabs.map(tab => (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={activePlatform === tab.id}
                onClick={() => setPlatform(tab.id)}
              >
                {tab.label}
              </button>
            ))}
          </div>
          <button
            type="button"
            aria-label="刷新热点" className="wb-chip wb-hot-news-refresh"
            disabled={loading || refreshing}
            onClick={() => void handleRefresh()}
          >
            <RefreshCw size={13} style={refreshing ? { animation: "spin 1s linear infinite" } : undefined} />
            <span>{refreshing ? "拉取中" : "刷新"}</span>
          </button>
        </div>
      </header>

      {loading && !items.length ? (
        <div className="wb-hot-news-loading">
          <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} />
          <span>正在拉取各平台今日热点…</span>
        </div>
      ) : filtered.length ? (
        <div className="wb-hot-news-grid" key={activePlatform}>
          {filtered.map(item => {
            const active = selectedNewsId === item.id;
            const platLabel = item.platform_label || "全网新闻";
            return (
              <button
                key={item.id}
                type="button"
                className="wb-hot-news-card"
                aria-pressed={active}
                onClick={() => onSelectNews(item)}
              >
                <div className="wb-hot-news-meta">
                  <span className="wb-hot-news-cat" data-cat={item.platform || item.category}>
                    {platLabel}
                  </span>
                  <span className="wb-hot-news-source">
                    {item.category_label}
                    {item.hot_value ? ` · ${item.hot_value}` : ""}
                  </span>
                  <ArrowUpRight size={14} className="wb-hot-news-arrow" aria-hidden="true" />
                </div>
                <strong className="wb-hot-news-headline">{item.headline}</strong>
                <p className="wb-hot-news-bridge">{item.bridge_angle}</p>
              </button>
            );
          })}
        </div>
      ) : (
        <div className="wb-hot-news-empty">
          <span>{feed?.notice || "暂无今日热点"}</span>
          <button type="button" className="wb-chip" disabled={refreshing} onClick={() => void handleRefresh()}>
            重新拉取
          </button>
        </div>
      )}
    </section>
  );
}
