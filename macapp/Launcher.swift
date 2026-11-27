// 超级清单后台.app: starts 超级清单's background program (`SuperListBackground <python> -u -m agent_matrix.listen`)
// as its child, so macOS counts what the background reads as this app's — the owner gives this app
// 「完全磁盘访问权限」 once, to read WeChat.
//
// Kept tiny and left alone on purpose: macOS ties that permission to this exact build. 超级清单.app (the menu bar
// and window) changes with every update; this does not, so the permission survives updates. build.sh rebuilds it
// only when this file changes — change it only when there is no other way.
import Foundation

var child: pid_t = 0

let argv = Array(CommandLine.arguments.dropFirst())
guard let path = argv.first else {
    fputs("用法：SuperListBackground <程序> [参数…]\n", stderr)
    exit(64)
}
setenv("XIAOBO_APP", Bundle.main.bundlePath, 1)   // the background names this app when it asks for the permission
var cargs: [UnsafeMutablePointer<CChar>?] = argv.map { strdup($0) }
cargs.append(nil)
let rc = posix_spawn(&child, path, nil, nil, cargs, environ)
if rc != 0 {
    fputs("超级清单后台启动失败：\(String(cString: strerror(rc)))\n", stderr)
    exit(1)
}
for sig in [SIGTERM, SIGINT, SIGHUP] {   // stopping this stops the program it runs
    signal(sig) { s in if child > 0 { kill(child, s) } }
}
var status: Int32 = 0
while waitpid(child, &status, 0) == -1 && errno == EINTR {}
exit((status & 0x7f) == 0 ? (status >> 8) & 0xff : 128 + (status & 0x7f))
