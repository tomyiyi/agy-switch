import Foundation
import Darwin

actor AgyEngineBridge {
    static let shared = AgyEngineBridge()

    struct CLIResult: Sendable {
        let exitCode: Int32
        let stdout: Data
        let stderr: String
        let timedOut: Bool
        let cancelled: Bool
    }

    enum DoctorCommand: String, CaseIterable, Sendable {
        case doctor = "--cli-doctor"
        case egressHealth = "--cli-egress-health"
        case phase1Audit = "--cli-phase1-audit"
    }

    // 只填通过验收的后端发布包内 server.py 的摘要；必须同时验收其同包依赖。
    // 当前后端的 doctor 会探公网并写状态，默认不执行它。
    private let approvedReadOnlySHA256: String?
    private var streams: [UUID: StopFlag] = [:]

    init(approvedReadOnlySHA256: String? = nil) {
        self.approvedReadOnlySHA256 = approvedReadOnlySHA256?.lowercased()
    }

    nonisolated static func resolvePython3Path() -> String {
        let fm = FileManager.default
        // xcode-select -p 只查询开发者目录，不运行 python shim 或拉起安装器。
        let p = Process()
        let out = Pipe()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/xcode-select")
        p.arguments = ["-p"]
        p.standardOutput = out
        p.standardError = FileHandle.nullDevice
        p.environment = ["PATH": "/usr/bin:/bin"]
        if (try? p.run()) != nil {
            let data = out.fileHandleForReading.readDataToEndOfFile()
            p.waitUntilExit()
            let dir = String(decoding: data, as: UTF8.self)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            if p.terminationStatus == 0, dir.hasPrefix("/"),
               fm.isExecutableFile(atPath: dir + "/usr/bin/python3"),
               fm.isExecutableFile(atPath: "/usr/bin/python3") {
                return "/usr/bin/python3"
            }
        }
        return ["/opt/homebrew/bin/python3", "/usr/local/bin/python3"]
            .first(where: { fm.isExecutableFile(atPath: $0) }) ?? ""
    }

    func run(scriptPath: String, args: [String], timeout: TimeInterval = 30) async -> CLIResult {
        // 禁止通过通用入口绕过诊断门禁。
        if args.contains(where: { arg in
            DoctorCommand.allCases.contains { arg == $0.rawValue || arg.hasPrefix($0.rawValue + "=") }
        }) {
            return Self.failure("诊断命令必须通过 runDoctorStream 执行。")
        }
        return await Self.runWorker(scriptPath, args, timeout, StopFlag(), nil, nil)
    }

    func runDoctorStream(
        scriptPath: String, command: DoctorCommand, timeout: TimeInterval = 45,
        onLine: @escaping @Sendable (String) -> Void
    ) async -> CLIResult {
        await runDoctorStream(scriptPath: scriptPath, command: command,
                              runID: UUID(), timeout: timeout, onLine: onLine)
    }

    func runDoctorStream(
        scriptPath: String, command: DoctorCommand, runID: UUID,
        timeout: TimeInterval = 45, onLine: @escaping @Sendable (String) -> Void
    ) async -> CLIResult {
        guard streams[runID] == nil else { return Self.failure("runID 已在执行。") }
        let pin = approvedReadOnlySHA256
        if command != .egressHealth,
           pin?.utf8.count != 64 || pin?.unicodeScalars.allSatisfy({
               "0123456789abcdef".unicodeScalars.contains($0)
           }) != true {
            return Self.failure("只读门禁：当前后端未绑定已审计的发布摘要，未启动该命令。")
        }
        let stop = StopFlag()
        streams[runID] = stop
        defer { streams.removeValue(forKey: runID) }
        return await Self.runWorker(scriptPath, [command.rawValue], timeout, stop, pin, onLine)
    }

    // nil 表示本桥的全部诊断；共享实例上的抽屉应始终传本次 UUID。
    func cancelStream(runID: UUID?) {
        if let runID { streams[runID]?.cancel() }
        else { streams.values.forEach { $0.cancel() } }
    }

    private final class StopFlag: @unchecked Sendable {
        private let lock = NSLock()
        private var value = false

        var cancelled: Bool {
            lock.lock()
            defer { lock.unlock() }
            return value
        }

        func cancel() {
            lock.lock()
            value = true
            lock.unlock()
        }
    }

    private struct LineAccumulator {
        private var pending = Data()
        private var dropped = false
        private static let maxLine = 128 * 1024

        mutating func append(_ chunk: Data, emit: (String) -> Void) {
            var start = chunk.startIndex
            while start < chunk.endIndex {
                let end = chunk[start...].firstIndex(of: 10) ?? chunk.endIndex
                if !dropped {
                    if pending.count + (end - start) <= Self.maxLine {
                        pending.append(contentsOf: chunk[start..<end])
                    } else {
                        pending.removeAll(keepingCapacity: true)
                        dropped = true
                    }
                }
                guard end < chunk.endIndex else { break }
                flush(emit)
                start = end + 1
            }
        }

        mutating func finish(_ emit: (String) -> Void) {
            if dropped || !pending.isEmpty { flush(emit) }
        }

        private mutating func flush(_ emit: (String) -> Void) {
            if dropped {
                emit("［单行过长，日志省略；原始 stdout 仍独立保留］")
            } else {
                if pending.last == 13 { pending.removeLast() }
                emit(String(decoding: pending, as: UTF8.self))
            }
            pending.removeAll(keepingCapacity: true)
            dropped = false
        }
    }

    private static let workers = DispatchQueue(label: "agy.engine.worker",
                                                qos: .userInitiated, attributes: .concurrent)
    private static let outputLimit = 16 * 1024 * 1024

    private nonisolated static func failure(_ reason: String, cancelled: Bool = false) -> CLIResult {
        CLIResult(exitCode: cancelled ? 130 : 125, stdout: Data(), stderr: reason,
                  timedOut: false, cancelled: cancelled)
    }

    private nonisolated static func runWorker(
        _ script: String, _ args: [String], _ timeout: TimeInterval, _ stop: StopFlag,
        _ auditedDigest: String?, _ onLine: (@Sendable (String) -> Void)?
    ) async -> CLIResult {
        await withTaskCancellationHandler {
            await withCheckedContinuation { continuation in
                workers.async {
                    continuation.resume(returning: execute(
                        script, args, timeout, stop, auditedDigest, onLine
                    ))
                }
            }
        } onCancel: {
            stop.cancel()
        }
    }

    private nonisolated static func checked(_ rc: Int32) throws {
        if rc != 0 { throw NSError(domain: NSPOSIXErrorDomain, code: Int(rc)) }
    }

    private nonisolated static func spawn(
        _ python: String, argv: [String], stdout: Int32, stderr: Int32
    ) throws -> pid_t {
        var actions: posix_spawn_file_actions_t?
        var attributes: posix_spawnattr_t?
        try checked(posix_spawn_file_actions_init(&actions))
        defer { posix_spawn_file_actions_destroy(&actions) }
        try checked(posix_spawnattr_init(&attributes))
        defer { posix_spawnattr_destroy(&attributes) }

        try checked(posix_spawnattr_setflags(&attributes, Int16(POSIX_SPAWN_SETPGROUP)))
        try checked(posix_spawnattr_setpgroup(&attributes, 0))
        try checked(posix_spawn_file_actions_addopen(&actions, STDIN_FILENO, "/dev/null", O_RDONLY, 0))
        try checked(posix_spawn_file_actions_adddup2(&actions, stdout, STDOUT_FILENO))
        try checked(posix_spawn_file_actions_adddup2(&actions, stderr, STDERR_FILENO))

        var env = ProcessInfo.processInfo.environment.filter { key, _ in
            !key.hasPrefix("PYTHON") && !key.hasPrefix("DYLD_") && key != "DEVELOPER_DIR"
        }
        if let home = env["HOME"],
           let range = home.range(of: "/.antigravity_multi_instances/"), range.lowerBound != home.startIndex {
            env["HOME"] = String(home[..<range.lowerBound])
        }
        env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"
        let values = env.map { "\($0.key)=\($0.value)" }
        var cArgs = argv.map { strdup($0) }
        var cEnv = values.map { strdup($0) }
        defer { cArgs.forEach { free($0) }; cEnv.forEach { free($0) } }
        guard !cArgs.contains(where: { $0 == nil }), !cEnv.contains(where: { $0 == nil }) else {
            try checked(ENOMEM)
            return 0
        }
        cArgs.append(nil)
        cEnv.append(nil)

        var pid: pid_t = 0
        try checked(posix_spawn(&pid, python, &actions, &attributes, &cArgs, &cEnv))
        return pid
    }

    // 验证的是这次实际执行的入口字节，而不是先验签、再另开文件执行。
    // 同目录 import 仍依赖已审计的可信发布包，不是 Python 沙盒。
    private static let pinnedEntrypoint = """
    import hashlib, hmac, os, sys
    path, expected, *args = sys.argv[1:]
    with open(path, 'rb') as source:
        data = source.read(4194305)
    if len(data) > 4194304 or not hmac.compare_digest(hashlib.sha256(data).hexdigest(), expected):
        sys.exit('Read-only backend: engine SHA-256 mismatch; command not started.')
    sys.argv = [path, *args]
    sys.path.insert(0, os.path.dirname(path))
    exec(compile(data, path, 'exec'), {'__name__': '__main__', '__file__': path, '__package__': None})
    """

    private nonisolated static func execute(
        _ script: String, _ args: [String], _ timeout: TimeInterval, _ stop: StopFlag,
        _ pin: String?, _ onLine: (@Sendable (String) -> Void)?
    ) -> CLIResult {
        guard !stop.cancelled else { return failure("已中止。", cancelled: true) }
        guard timeout.isFinite, timeout > 0, script.hasPrefix("/"),
              !([script] + args).contains(where: { $0.utf8.contains(0) }) else {
            return failure("脚本必须是绝对路径，参数及超时必须有效。")
        }
        let python = resolvePython3Path()
        guard !python.isEmpty else { return failure("未找到可直接运行的 Python 3。") }

        let info = ProcessInfo.processInfo
        let activity = info.beginActivity(options: [.userInitiatedAllowingIdleSystemSleep],
                                          reason: "AGY local CLI")
        defer { info.endActivity(activity) }

        let fm = FileManager.default
        let dir = fm.temporaryDirectory.appendingPathComponent("agy-engine-" + UUID().uuidString)
        do {
            try fm.createDirectory(at: dir, withIntermediateDirectories: false,
                                   attributes: [.posixPermissions: 0o700])
            defer { try? fm.removeItem(at: dir) }
            let outURL = dir.appendingPathComponent("stdout")
            let errURL = dir.appendingPathComponent("stderr")
            let outFD = open(outURL.path, O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC, 0o600)
            guard outFD >= 0 else { return failure("无法创建 stdout 文件：errno \(errno)") }
            defer { close(outFD) }
            let errFD = open(errURL.path, O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC, 0o600)
            guard errFD >= 0 else { return failure("无法创建 stderr 文件：errno \(errno)") }
            defer { close(errFD) }
            let reader = try FileHandle(forReadingFrom: outURL)
            defer { try? reader.close() }

            guard !stop.cancelled else { return failure("已中止。", cancelled: true) }
            var argv = [python, "-E", "-B", "-u"]
            if let pin { argv += ["-c", pinnedEntrypoint, script, pin] + args }
            else { argv += [script] + args }
            let pid = try spawn(python, argv: argv, stdout: outFD, stderr: errFD)
            let deadline = info.systemUptime + timeout
            var stdout = Data()
            var acc = LineAccumulator()
            var status: Int32 = 0
            var timedOut = false
            var cancelled = false
            var errorText = ""

            func drain(_ maxChunks: Int) {
                for _ in 0..<maxChunks where stdout.count < outputLimit {
                    do {
                        guard let part = try reader.read(upToCount: min(65536, outputLimit - stdout.count)),
                              !part.isEmpty else { break }
                        stdout.append(part)
                        if let onLine { acc.append(part, emit: onLine) }
                    } catch {
                        errorText = "stdout 读取失败：\(error.localizedDescription)"
                        break
                    }
                }
            }

            while true {
                drain(4)
                var errStat = stat()
                let oversized = stdout.count >= outputLimit ||
                    (fstat(errFD, &errStat) == 0 && errStat.st_size > off_t(outputLimit))
                cancelled = stop.cancelled
                timedOut = !cancelled && info.systemUptime >= deadline
                if oversized { errorText = "CLI 输出达到安全上限，已停止。" }
                if cancelled || timedOut || !errorText.isEmpty {
                    // leader 尚未被 waitpid 回收；升级到 KILL 前不释放其 PID。
                    // 不做全局进程搜索，也不向已经回收的 PID/PGID 发信号。
                    if kill(-pid, SIGTERM) != 0 && errno != ESRCH {
                        errorText += "\nSIGTERM 失败：errno \(errno)"
                    }
                    Thread.sleep(forTimeInterval: 0.35)
                    if kill(-pid, SIGKILL) != 0 && errno != ESRCH {
                        errorText += "\nSIGKILL 失败：errno \(errno)"
                    }
                    var waited: pid_t
                    repeat { waited = waitpid(pid, &status, 0) } while waited < 0 && errno == EINTR
                    if waited != pid { status = 125 << 8 }
                    break
                }

                let waited = waitpid(pid, &status, WNOHANG)
                if waited == pid { break }
                if waited < 0 && errno != EINTR {
                    errorText = "无法读取子进程退出状态：errno \(errno)"
                    status = 125 << 8
                    break
                }
                Thread.sleep(forTimeInterval: 0.06)
            }

            drain(outputLimit / 65536 + 1)
            if let onLine { acc.finish(onLine) }
            let errReader = try FileHandle(forReadingFrom: errURL)
            defer { try? errReader.close() }
            let errData = try errReader.read(upToCount: outputLimit + 1) ?? Data()
            if stdout.count >= outputLimit || errData.count > outputLimit {
                errorText += "\n输出达到读取上限，结果不作成功处理。"
            }
            let stderr = String(decoding: errData.prefix(outputLimit), as: UTF8.self)
            let signal = status & 0x7f
            let normalCode = signal == 0 ? (status >> 8) & 0xff : 128 + signal
            let code: Int32 = cancelled ? 130 : (timedOut ? 124 : (!errorText.isEmpty ? 125 : normalCode))
            return CLIResult(exitCode: code, stdout: stdout, stderr: stderr + errorText,
                             timedOut: timedOut, cancelled: cancelled)
        } catch {
            return failure(error.localizedDescription, cancelled: stop.cancelled)
        }
    }
}
