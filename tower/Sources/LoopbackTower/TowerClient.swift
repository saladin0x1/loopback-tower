import Foundation
import Darwin

/// Line-oriented client for the MockModem's "emulated RF" socket.
/// The mock APK listens on 127.0.0.1:6041 inside the emulator guest;
/// `adb forward tcp:<hostPort> tcp:6041` maps a Mac port onto it.
struct TowerClient {
    let host: String
    let port: Int
    var timeoutSeconds: Double = 10

    /// Send one command line, return the mock's reply line (or an ERR string).
    func send(_ line: String) -> String {
        let sock = socket(AF_INET, SOCK_STREAM, 0)
        guard sock >= 0 else { return "ERR socket() failed" }
        defer { close(sock) }

        // connect timeout
        var tv = timeval(tv_sec: Int(timeoutSeconds), tv_usec: 0)
        setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
        setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))

        var addr = sockaddr_in()
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = in_port_t(UInt16(port).bigEndian)
        var inAddr = in_addr()
        guard host.withCString({ inet_pton(AF_INET, $0, &inAddr) }) == 1 else {
            return "ERR bad host \(host)"
        }
        addr.sin_addr = inAddr

        // Non-blocking connect with a hard timeout, so a bad tunnel / stuck listener
        // returns an ERR instead of hanging the UI spinner forever.
        let flags = fcntl(sock, F_GETFL, 0)
        _ = fcntl(sock, F_SETFL, flags | O_NONBLOCK)
        let rc = withUnsafePointer(to: &addr) { ptr -> Int32 in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                connect(sock, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        if rc != 0 {
            if errno != EINPROGRESS {
                return "ERR connect \(host):\(port) failed (is the tunnel up? adb forward tcp:\(port) tcp:6041)"
            }
            var pfd = pollfd(fd: sock, events: Int16(POLLOUT), revents: 0)
            let pr = poll(&pfd, nfds_t(1), Int32(timeoutSeconds * 1000))
            if pr <= 0 {
                return "ERR connect timeout \(host):\(port) (mock listening? tunnel up?)"
            }
            var soErr: Int32 = 0
            var soLen = socklen_t(MemoryLayout<Int32>.size)
            getsockopt(sock, SOL_SOCKET, SO_ERROR, &soErr, &soLen)
            if soErr != 0 { return "ERR connect \(host):\(port) refused" }
        }
        _ = fcntl(sock, F_SETFL, flags)   // restore blocking for the timed read/write below

        let request = Array((line + "\n").utf8)
        var sent = 0
        while sent < request.count {
            let n = request.withUnsafeBytes { buf -> Int in
                write(sock, buf.baseAddress!.advanced(by: sent), request.count - sent)
            }
            if n <= 0 { return "ERR write failed" }
            sent += n
        }

        var data: [UInt8] = []
        while !data.contains(0x0A) {
            var chunk = [UInt8](repeating: 0, count: 4096)
            let n = chunk.withUnsafeMutableBytes { read(sock, $0.baseAddress, 4096) }
            if n <= 0 { break }
            data.append(contentsOf: chunk[0..<n])
        }
        return String(decoding: data, as: UTF8.self)
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }
}
