import UIKit
import WebKit
import CryptoKit

@main
final class AppDelegate: UIResponder, UIApplicationDelegate {
    var window: UIWindow?
    func application(_ application: UIApplication, didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        let window = UIWindow(frame: UIScreen.main.bounds)
        window.rootViewController = StudyController()
        window.makeKeyAndVisible()
        self.window = window
        return true
    }

    func applicationWillResignActive(_ application: UIApplication) {
        (window?.rootViewController as? StudyController)?.pause()
    }
}

private typealias Object = [String: Any]
private enum StudyError: Error { case invalid, missing, busy }
private let site = Bundle.main.resourceURL!.appendingPathComponent("site", isDirectory: true)
private let home = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
private let records = home.appendingPathComponent("study.json")
private let audio = home.appendingPathComponent("listening", isDirectory: true)

private func json(_ file: URL) throws -> Object {
    guard let value = try JSONSerialization.jsonObject(with: Data(contentsOf: file)) as? Object else {
        throw StudyError.invalid
    }
    return value
}

private final class StudyController: UIViewController, WKNavigationDelegate, WKScriptMessageHandler, WKURLSchemeHandler {
    private let storage = DispatchQueue(label: "cet.study.store")
    private var browser: WKWebView!
    private var library: AudioLibrary!

    private var started = false
    private let loading = UILabel()

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .systemBackground
        loading.frame = view.bounds
        loading.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        loading.textAlignment = .center
        loading.textColor = .secondaryLabel
        loading.text = "正在打开本机题库…"
        view.addSubview(loading)
    }

    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        guard !started else { return }
        started = true
        // Let UIKit finish the initial presentation before starting WebKit.
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { [weak self] in
            self?.openPractice()
        }
    }

    private func openPractice() {
        do {
            try FileManager.default.createDirectory(at: audio, withIntermediateDirectories: true)
            var downloads = audio
            var flags = URLResourceValues()
            flags.isExcludedFromBackup = true
            try downloads.setResourceValues(flags)
            library = try AudioLibrary(bundle: site)
        } catch {
            loading.text = "无法打开本地题库，请检查安装包和剩余空间。"
            return
        }
        let config = WKWebViewConfiguration()
        config.setURLSchemeHandler(self, forURLScheme: "cet")
        config.userContentController.add(self, name: "cet")
        config.allowsInlineMediaPlayback = true
        browser = WKWebView(frame: .zero, configuration: config)
        browser.navigationDelegate = self
        browser.scrollView.contentInsetAdjustmentBehavior = .never
        browser.translatesAutoresizingMaskIntoConstraints = false
        loading.removeFromSuperview()
        view.addSubview(browser)
        let safe = view.safeAreaLayoutGuide
        NSLayoutConstraint.activate([
            browser.leadingAnchor.constraint(equalTo: safe.leadingAnchor),
            browser.trailingAnchor.constraint(equalTo: safe.trailingAnchor),
            browser.topAnchor.constraint(equalTo: safe.topAnchor),
            browser.bottomAnchor.constraint(equalTo: safe.bottomAnchor)
        ])
        browser.load(URLRequest(url: URL(string: "cet://local/index.html")!))
        #if targetEnvironment(simulator)
        if ProcessInfo.processInfo.arguments.contains("--verify-cet") { checkPractice() }
        #endif
    }

    #if targetEnvironment(simulator)
    // Exercise the real WKWebView, bank bridge and native persistence on fresh CI devices.
    private func checkPractice() {
        let script = """
        (() => {
            const card = document.querySelector('.qcard')
            if (card) return 'ready'
            const start = document.querySelector('.hero-cta')
            if (start && !window.cetClicked) { window.cetClicked = true; start.click() }
            return document.body?.innerText?.slice(0,300) || 'waiting'
        })()
        """
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) {
            self.browser.evaluateJavaScript(script) { result, error in
                let status = result as? String ?? String(describing: error)
                try? status.write(to: home.appendingPathComponent("smoke.txt"), atomically: true, encoding: .utf8)
                if status != "ready" { self.checkPractice() }
            }
        }
    }
    #endif


    func pause() {
        browser?.evaluateJavaScript("window.dispatchEvent(new Event('cet-pause'))")
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = action.request.url
        decisionHandler(url?.scheme == "cet" && url?.host == "local" && url?.path == "/index.html" ? .allow : .cancel)
    }

    // Only bundled resources and verified listening files are visible to the page.
    func webView(_ webView: WKWebView, start task: WKURLSchemeTask) {
        do {
            guard let url = task.request.url, url.host == "local", !url.pathComponents.contains("..") else { throw StudyError.invalid }
            let file: URL
            if url.path.hasPrefix("/sound/") {
                let key = url.deletingPathExtension().lastPathComponent
                guard let track = library.tracks[key], track.ready else { throw StudyError.missing }
                file = track.url
            } else {
                file = site.appendingPathComponent(url.path).standardizedFileURL
                guard file.path.hasPrefix(site.path + "/") else { throw StudyError.invalid }
            }
            let types = ["js":"text/javascript","css":"text/css","html":"text/html","svg":"image/svg+xml",
                         "json":"application/json","png":"image/png","webp":"image/webp","m4a":"audio/mp4"]
            var data = try Data(contentsOf: file, options: .mappedIfSafe)
            let total = data.count
            var status = 200
            var headers = ["Content-Type":types[file.pathExtension] ?? "image/jpeg", "Accept-Ranges":"bytes",
                           "Access-Control-Allow-Origin":"*", "Cache-Control":"no-store",
                           "Content-Security-Policy":"default-src 'self' cet:; script-src 'self' cet: 'unsafe-inline'; style-src 'self' cet: 'unsafe-inline'; img-src 'self' cet: data:; media-src 'self' blob:; frame-src 'none'; object-src 'none'"]
            if let range = task.request.value(forHTTPHeaderField:"Range"), range.hasPrefix("bytes=") {
                let parts = range.dropFirst(6).split(separator:"-",omittingEmptySubsequences:false)
                guard parts.count == 2 else { throw StudyError.invalid }
                let end = parts[0].isEmpty ? total-1 : min(total-1, Int(parts[1]) ?? (total-1))
                let start = parts[0].isEmpty ? max(0,total-(Int(parts[1]) ?? 0)) : (Int(parts[0]) ?? -1)
                guard start >= 0 && start <= end else { throw StudyError.invalid }
                headers["Content-Range"] = "bytes \(start)-\(end)/\(total)"
                data = data.subdata(in:start..<(end+1))
                status = 206
            }
            headers["Content-Length"] = String(data.count)
            guard let response = HTTPURLResponse(url:url,statusCode:status,httpVersion:"HTTP/1.1",headerFields:headers) else { throw StudyError.invalid }
            task.didReceive(response)
            task.didReceive(data)
            task.didFinish()
        } catch { task.didFailWithError(error) }
    }
    func webView(_ webView: WKWebView, stop task: WKURLSchemeTask) {}

    private func reply(_ id:Int, _ value:Any = NSNull(), error:String? = nil) {
        DispatchQueue.main.async {
            let failure: Any = error as Any? ?? NSNull()
            self.browser.callAsyncJavaScript("window.cetReply(id, failure, value)", arguments:
                ["id":id,"failure":failure,"value":value], in:nil, in:.page, completionHandler:nil)
        }
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, let origin = message.frameInfo.request.url ?? browser.url,
              origin.scheme == "cet", origin.host == "local",
              let text = message.body as? String,
              let row = try? JSONSerialization.jsonObject(with: Data(text.utf8)) as? Object,
              let op = row["op"] as? String, let id = row["id"] as? Int else { return }
        let key = row["payload"] as? String ?? ""
        if op == "export", let doc = row["payload"] as? Object, let name = doc["name"] as? String,
           let content = doc["content"] as? String {
            let url = FileManager.default.temporaryDirectory.appendingPathComponent((name as NSString).lastPathComponent)
            do {
                try content.write(to:url,atomically:true,encoding:.utf8)
                let sheet = UIActivityViewController(activityItems:[url],applicationActivities:nil)
                sheet.popoverPresentationController?.sourceView = view
                sheet.popoverPresentationController?.sourceRect = CGRect(x:view.bounds.midX,y:view.bounds.midY,width:1,height:1)
                sheet.completionWithItemsHandler = { _, ok, _, _ in
                    try? FileManager.default.removeItem(at:url)
                    self.reply(id,error:ok ? nil : "已取消导出")
                }
                present(sheet, animated:true)
            } catch { reply(id,error:"无法写入导出文件") }
            return
        }
        if op == "download" {
            library.download(key) { error in self.reply(id,error:error) }
            return
        }
        if op == "cancel" { library.cancel(key); reply(id); return }
        storage.async {
            do {
                switch op {
                case "audioChunk":
                    guard let input = row["payload"] as? Object, let hash = input["id"] as? String,
                          let item = self.library.tracks[hash], item.ready,
                          let offset = input["offset"] as? Int, offset >= 0, offset <= item.size else { throw StudyError.invalid }
                    let handle = try FileHandle(forReadingFrom:item.url)
                    defer { try? handle.close() }
                    try handle.seek(toOffset:UInt64(offset))
                    let bytes = try handle.read(upToCount:524288) ?? Data()
                    self.reply(id,bytes.base64EncodedString())
                case "asset":
                    guard key.range(of:"^[a-z0-9-]+$",options:.regularExpression) != nil else { throw StudyError.invalid }
                    self.reply(id,try json(site.appendingPathComponent("bank/\(key).json")))
                case "load", "save":
                    var state = FileManager.default.fileExists(atPath:records.path) ? try json(records) : [:]
                    if op == "load" { self.reply(id,state); return }
                    guard let changes = row["payload"] as? Object else { throw StudyError.invalid }
                    state.merge(changes) { _, new in new }
                    try JSONSerialization.data(withJSONObject:state).write(to:records,options:.atomic)
                    self.reply(id)
                case "files":
                    self.reply(id,self.library.tracks.mapValues { $0.ready ? $0.size : -$0.partial })
                case "remove":
                    guard let item = self.library.tracks[key] else { throw StudyError.invalid }
                    for file in [item.url,item.temp] where FileManager.default.fileExists(atPath:file.path) {
                        try FileManager.default.removeItem(at:file)
                    }
                    self.reply(id)
                default: throw StudyError.invalid
                }
            } catch { self.reply(id,error:"本机操作失败，请检查存储空间") }
        }
    }
}

private struct Track: Decodable {
    let sha256: String
    let offset: Int
    let size: Int
    var url: URL { audio.appendingPathComponent(sha256 + ".m4a") }
    var temp: URL { audio.appendingPathComponent(sha256 + ".part") }
    var ready: Bool { (try? url.resourceValues(forKeys:[.fileSizeKey]).fileSize) == size }
    var partial: Int { (try? temp.resourceValues(forKeys:[.fileSizeKey]).fileSize) ?? 0 }
}

private final class AudioLibrary: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    private struct Manifest: Decodable { let url:URL; let length:Int; let files:[Track] }
    private let manifest: Manifest
    let tracks: [String:Track]
    private var active: Track?
    private var request: URLSessionDataTask?
    private var file: FileHandle?
    private var complete: ((String?) -> Void)?
    private var expected = ""
    private var failed = false
    private lazy var session = URLSession(configuration:.ephemeral,delegate:self,delegateQueue:.main)

    init(bundle: URL) throws {
        let data = try Data(contentsOf:bundle.appendingPathComponent("bank/audio.json"))
        let catalog = try JSONDecoder().decode(Manifest.self,from:data)
        manifest = catalog
        tracks = Dictionary(uniqueKeysWithValues:catalog.files.map { ($0.sha256,$0) })
        super.init()
    }
    func download(_ key:String, then callback:@escaping (String?) -> Void) {
        guard active == nil,let item = tracks[key] else {callback("当前任务尚未结束");return}
        if item.ready {callback(nil);return}
        if item.partial > item.size {try? FileManager.default.removeItem(at:item.temp)}
        active = item
        complete = callback
        failed = false
        if item.partial == item.size { finish(true);return }
        let first = item.offset + item.partial
        let last = item.offset + item.size - 1
        expected = "bytes \(first)-\(last)/\(manifest.length)"
        var req = URLRequest(url:manifest.url)
        req.setValue("bytes=\(first)-\(last)",forHTTPHeaderField:"Range")
        req.setValue("identity",forHTTPHeaderField:"Accept-Encoding")
        request = session.dataTask(with:req)
        request?.resume()
    }
    func cancel(_ key:String) { if active?.sha256 == key {request?.cancel()} }
    func urlSession(_ session:URLSession, task:URLSessionTask, willPerformHTTPRedirection response:HTTPURLResponse,
                    newRequest request:URLRequest, completionHandler:@escaping (URLRequest?) -> Void) {
        var redirect = request
        let host = request.url?.host ?? ""
        guard request.url?.scheme == "https", host == "github.com" || host.hasSuffix(".githubusercontent.com") else {
            completionHandler(nil);return
        }
        redirect.setValue(task.originalRequest?.value(forHTTPHeaderField:"Range"),forHTTPHeaderField:"Range")
        redirect.setValue("identity",forHTTPHeaderField:"Accept-Encoding")
        completionHandler(redirect)
    }
    func urlSession(_ session:URLSession, dataTask:URLSessionDataTask, didReceive response:URLResponse,
                    completionHandler:@escaping (URLSession.ResponseDisposition) -> Void) {
        guard let item = active,let http = response as? HTTPURLResponse, http.statusCode == 206,
              http.value(forHTTPHeaderField:"Content-Range") == expected,
              http.expectedContentLength == Int64(item.size-item.partial) else {completionHandler(.cancel);return}
        do {
            if !FileManager.default.fileExists(atPath:item.temp.path) {try Data().write(to:item.temp)}
            file = try FileHandle(forWritingTo:item.temp)
            try file?.seekToEnd()
            completionHandler(.allow)
        } catch {completionHandler(.cancel)}
    }
    func urlSession(_ session:URLSession,dataTask:URLSessionDataTask,didReceive data:Data) {
        do { try file?.write(contentsOf:data) } catch {failed=true;dataTask.cancel()}
    }
    func urlSession(_ session:URLSession,task:URLSessionTask,didCompleteWithError error:Error?) {
        finish(!failed && error == nil)
    }
    private func finish(_ ok:Bool) {
        try? file?.close()
        file=nil
        defer {active=nil;request=nil;complete=nil}
        guard ok, let item = active, item.partial == item.size else {complete?("下载中断，可稍后续传");return}
        do {
            let digest = SHA256.hash(data:try Data(contentsOf:item.temp, options:.mappedIfSafe))
                .map { String(format:"%02x",$0) }.joined()
            guard digest == item.sha256 else {
                try? FileManager.default.removeItem(at:item.temp)
                throw StudyError.invalid
            }
            if FileManager.default.fileExists(atPath:item.url.path) {try FileManager.default.removeItem(at:item.url)}
            try FileManager.default.moveItem(at:item.temp,to:item.url)
            complete?(nil)
        } catch { complete?("音频未通过校验或保存失败") }
    }
}
