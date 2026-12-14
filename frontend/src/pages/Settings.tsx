import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { getSettings, updateSettings } from '../api'
import Icon from '../components/Icon'
import ThemeToggle from '../components/ThemeToggle'
import { UpdateSettings } from '../components/UpdateNotice'
import { getDesktopApi, type DesktopInfo } from '../desktop'

interface SettingsData {
  brand_name: string
  app_version: string
  bank_version: string
  project_dir: string
  data_dir: string
  db_path: string
  db_size_bytes: number
  settings_path: string
  resource_directory: string
  resolved_resource_dir: string
  resource_exists: boolean
  audio_edition: string
  audio_available_count: number
  audio_total_count: number
  pdf_resource_directory: string
  resolved_pdf_dir: string
  pdf_exists: boolean
  pdf_available: boolean
  pdf_sample_found: number
  pdf_sample_total: number
}

function formatBytes(bytes: number): string {
  if (!bytes || bytes < 1024) return `${bytes || 0} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

export default function Settings() {
  const desktop = getDesktopApi()
  const [data, setData] = useState<SettingsData | null>(null)
  const [desktopInfo, setDesktopInfo] = useState<DesktopInfo | null>(null)
  const [resourceDir, setResourceDir] = useState('')
  const [pdfDir, setPdfDir] = useState('')
  const [saving, setSaving] = useState(false)
  const [loading, setLoading] = useState(true)
  const [notice, setNotice] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null)

  async function load() {
    setLoading(true)
    try {
      const s: SettingsData = await getSettings()
      setData(s)
      setResourceDir(s.resource_directory || '')
      setPdfDir(s.pdf_resource_directory || '')
    } catch (e: any) {
      setNotice({ kind: 'err', text: `读取设置失败：${e?.message || e}` })
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
    desktop?.getDesktopInfo().then(setDesktopInfo).catch(() => {})
  }, [])

  async function save(patch: { resource_directory?: string; pdf_resource_directory?: string }, okText: string) {
    setSaving(true)
    setNotice(null)
    try {
      const updated: SettingsData = await updateSettings(patch)
      setData(updated)
      setResourceDir(updated.resource_directory || '')
      setPdfDir(updated.pdf_resource_directory || '')
      setNotice({ kind: 'ok', text: okText })
    } catch (e: any) {
      setNotice({ kind: 'err', text: e?.message || '保存设置失败' })
    } finally {
      setSaving(false)
    }
  }

  async function pickResourceDir() {
    if (!desktop) return
    const picked = await desktop.pickDirectory('选择包含听力音频与真题资源的文件夹', data?.resolved_resource_dir)
    if (!picked) return
    setResourceDir(picked)
    await save({ resource_directory: picked }, '已更新听力/资源目录并立即生效')
  }

  async function pickPdfDir() {
    if (!desktop) return
    const picked = await desktop.pickDirectory('选择原卷 PDF 文件夹', data?.resolved_pdf_dir || data?.resolved_resource_dir)
    if (!picked) return
    setPdfDir(picked)
    await save({ pdf_resource_directory: picked }, '已更新原卷 PDF 目录并立即生效')
  }

  async function openFolder(pathStr: string | undefined) {
    if (!desktop || !pathStr) return
    const res = await desktop.openPath(pathStr)
    if (!res.ok) setNotice({ kind: 'err', text: `无法打开目录：${res.error || '目录不存在'}` })
  }

  if (loading && !data) {
    return <div className="loading" role="status"><span className="spinner"/>正在读取应用设置…</div>
  }

  return (
    <div className="settings-page">
      <div className="page-heading">
        <span className="eyebrow"><Icon name="settings" size={14}/>桌面应用与本地存储</span>
        <h1>应用设置</h1>
        <p>在这里管理听力音频目录、原卷 PDF 路径、本地数据位置与界面外观，修改后无需重启立即生效。</p>
      </div>

      {notice && (
        <div className={`notice${notice.kind === 'err' ? ' error' : ''}`} role="status">
          <span><Icon name={notice.kind === 'err' ? 'alert' : 'check'} size={16}/>{notice.text}</span>
          <button type="button" className="sm" onClick={() => setNotice(null)}>知道了</button>
        </div>
      )}

      {data && (
        <div className="settings-grid">
          <section className="card settings-card">
            <div className="settings-card-head">
              <div>
                <h2><Icon name="headphones" size={19}/>听力与资源目录</h2>
                <p className="muted small">可直接指向外置盘/原题库目录（例如 F 盘真题文件夹），无需拷贝 2.6 GB 音频文件。</p>
              </div>
              <span className={`tag ${data.audio_available_count > 0 ? 'ok' : 'warn'}`}>
                {data.audio_available_count > 0
                  ? `已就绪 · ${data.audio_available_count} / ${data.audio_total_count} 套音频`
                  : '未挂载音频 · 文字刷题不受影响'}
              </span>
            </div>

            <div className="settings-field">
              <label htmlFor="settings-resource-dir">当前配置路径</label>
              <div className="settings-input-row">
                <input
                  id="settings-resource-dir"
                  type="text"
                  value={resourceDir}
                  onChange={e => setResourceDir(e.target.value)}
                  placeholder="例如 resources 或 F:\英语六级历年真题"
                />
                {desktop && (
                  <button type="button" disabled={saving} onClick={pickResourceDir}>
                    <Icon name="folder" size={15}/>选择文件夹…
                  </button>
                )}
                <button
                  type="button"
                  className="primary"
                  disabled={saving}
                  onClick={() => save({ resource_directory: resourceDir }, '已保存听力/资源目录并立即生效')}
                >
                  保存并生效
                </button>
              </div>
              <div className="settings-meta-row">
                <span className="muted small">实际解析路径：<code>{data.resolved_resource_dir}</code></span>
                <div className="settings-inline-actions">
                  {desktop && data.resource_exists && (
                    <button type="button" className="sm ghost" onClick={() => openFolder(data.resolved_resource_dir)}>
                      <Icon name="external" size={14}/>在资源管理器中打开
                    </button>
                  )}
                  <button
                    type="button"
                    className="sm ghost"
                    disabled={saving || data.resource_directory === 'resources'}
                    onClick={() => save({ resource_directory: 'resources' }, '已恢复默认资源目录')}
                  >
                    恢复默认
                  </button>
                </div>
              </div>
            </div>
          </section>

          <section className="card settings-card">
            <div className="settings-card-head">
              <div>
                <h2><Icon name="file" size={19}/>原卷 PDF 目录（可选）</h2>
                <p className="muted small">留空时自动复用上面的资源目录；如果你的原卷 PDF 存放在独立位置，可单独指定。</p>
              </div>
              <span className={`tag ${data.pdf_available ? 'ok' : ''}`}>
                {data.pdf_available ? '已检测到本地原卷 PDF' : '未配置或未检测到本地 PDF'}
              </span>
            </div>

            <div className="settings-field">
              <label htmlFor="settings-pdf-dir">PDF 目录路径</label>
              <div className="settings-input-row">
                <input
                  id="settings-pdf-dir"
                  type="text"
                  value={pdfDir}
                  onChange={e => setPdfDir(e.target.value)}
                  placeholder="留空则跟随上面的听力与资源目录"
                />
                {desktop && (
                  <button type="button" disabled={saving} onClick={pickPdfDir}>
                    <Icon name="folder" size={15}/>选择文件夹…
                  </button>
                )}
                <button
                  type="button"
                  className="primary"
                  disabled={saving}
                  onClick={() => save({ pdf_resource_directory: pdfDir }, '已保存 PDF 目录并立即生效')}
                >
                  保存
                </button>
              </div>
              <div className="settings-meta-row">
                <span className="muted small">
                  当前生效：<code>{data.resolved_pdf_dir || `${data.resolved_resource_dir}（跟随资源目录）`}</code>
                </span>
                <div className="settings-inline-actions">
                  {desktop && (data.resolved_pdf_dir || data.resource_exists) && (
                    <button type="button" className="sm ghost" onClick={() => openFolder(data.resolved_pdf_dir || data.resolved_resource_dir)}>
                      <Icon name="external" size={14}/>打开目录
                    </button>
                  )}
                  {data.pdf_resource_directory && (
                    <button
                      type="button"
                      className="sm ghost"
                      disabled={saving}
                      onClick={() => save({ pdf_resource_directory: '' }, '已清除独立 PDF 目录设置')}
                    >
                      清空
                    </button>
                  )}
                </div>
              </div>
            </div>
          </section>

          <section className="card settings-card">
            <div className="settings-card-head">
              <div>
                <h2><Icon name="shield" size={19}/>本地数据与安全存储</h2>
                <p className="muted small">全部做题进度、错题本、划线标记和主观题草稿均仅存于本机 SQLite 数据库中。</p>
              </div>
              <span className="tag info">{formatBytes(data.db_size_bytes)}</span>
            </div>

            <dl className="settings-kv">
              <div>
                <dt>数据库文件</dt>
                <dd><code>{data.db_path}</code></dd>
              </div>
              <div>
                <dt>配置文件</dt>
                <dd><code>{data.settings_path}</code></dd>
              </div>
              <div>
                <dt>工作目录</dt>
                <dd><code>{data.project_dir}</code></dd>
              </div>
            </dl>

            <div className="settings-actions-bar">
              {desktop && (
                <button type="button" onClick={() => openFolder(data.data_dir)}>
                  <Icon name="folder" size={15}/>打开数据目录
                </button>
              )}
              <Link to="/backup" className="button primary">
                <Icon name="backup" size={15}/>前往备份与恢复
              </Link>
            </div>
          </section>

          <section className="card settings-card">
            <div className="settings-card-head">
              <div>
                <h2><Icon name="sparkle" size={19}/>外观与客户端信息</h2>
                <p className="muted small">深浅色主题会自动同步到桌面窗口标题栏与系统原生控件。</p>
              </div>
              <span className="tag">{desktop ? 'Electron 桌面客户端' : '浏览器模式'}</span>
            </div>

            <div className="settings-appearance-row">
              <div>
                <strong>界面主题</strong>
                <p className="muted small" style={{ margin: '2px 0 0' }}>随时切换日间护眼暖白或夜间深色模式</p>
              </div>
              <div style={{ width: 160 }}>
                <ThemeToggle/>
              </div>
            </div>

            <dl className="settings-kv" style={{ marginTop: 16 }}>
              <div>
                <dt>应用版本</dt>
                <dd>{data.brand_name} v{data.app_version}（题库结构 v{data.bank_version}）</dd>
              </div>
              {desktopInfo && (
                <div>
                  <dt>桌面运行环境</dt>
                  <dd>Electron {desktopInfo.electronVersion} · Chromium {desktopInfo.chromeVersion} · 本地端口 {desktopInfo.port ?? '—'}</dd>
                </div>
              )}
            </dl>
            <UpdateSettings/>
          </section>
        </div>
      )}
    </div>
  )
}
