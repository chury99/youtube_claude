// auto_check.py가 쓰는 macOS Vision 도우미 (사용자 기준 2026-12-05, 결함 자동 점검).
// 프레임 이미지들을 순서대로 받아 한 줄에 하나씩 JSON으로 출력한다. 인터넷·외부 서비스를 쓰지 않는다.
//   fp_prev  : 앞 프레임과의 이미지 특징 거리 (갑자기 다른 그림으로 바뀌면 커짐)
//   fg       : 전경 물체 개수, fg_area: 전경이 차지하는 비율, inst: 물체별 [비율, 가운데 x]
//   text     : 화면 글자 [[글자, 확신도, x, y, w, h], ...] (좌표는 0~1, 왼쪽 위 기준)
// 빌드: swiftc -O scripts/vision_frames.swift -o scripts/.bin/vision_frames (auto_check.py가 알아서 함)
import Foundation
import Vision

var prev: VNFeaturePrintObservation? = nil
for path in CommandLine.arguments.dropFirst() {
    let h = VNImageRequestHandler(url: URL(fileURLWithPath: path))
    let fpReq = VNGenerateImageFeaturePrintRequest()
    let fgReq = VNGenerateForegroundInstanceMaskRequest()
    let txReq = VNRecognizeTextRequest()
    txReq.recognitionLevel = .accurate
    txReq.usesLanguageCorrection = false
    try? h.perform([fpReq, fgReq, txReq])

    var dp: Float = 0
    if let o = fpReq.results?.first {
        if let p = prev { try? o.computeDistance(&dp, to: p) }
        prev = o
    }
    var cnt = 0
    var total = 0.0
    var inst: [String] = []
    if let r = fgReq.results?.first {
        cnt = r.allInstances.count
        let m = r.instanceMask
        CVPixelBufferLockBaseAddress(m, .readOnly)
        let w = CVPixelBufferGetWidth(m), hh = CVPixelBufferGetHeight(m), bpr = CVPixelBufferGetBytesPerRow(m)
        let base = CVPixelBufferGetBaseAddress(m)!.assumingMemoryBound(to: UInt8.self)
        var area = [Int](repeating: 0, count: 256), sx = [Int](repeating: 0, count: 256)
        for y in 0..<hh { for x in 0..<w { let v = Int(base[y * bpr + x]); if v > 0 { area[v] += 1; sx[v] += x } } }
        CVPixelBufferUnlockBaseAddress(m, .readOnly)
        for i in r.allInstances where area[i] > 0 {
            let a = Double(area[i]) / Double(w * hh)
            total += a
            inst.append(String(format: "[%.3f,%.2f]", a, Double(sx[i]) / Double(area[i]) / Double(w)))
        }
    }
    var texts: [String] = []
    for t in txReq.results ?? [] {
        guard let c = t.topCandidates(1).first else { continue }
        let s = c.string.replacingOccurrences(of: "\\", with: "").replacingOccurrences(of: "\"", with: "")
        let b = t.boundingBox
        texts.append(String(format: "[\"%@\",%.2f,%.3f,%.3f,%.3f,%.3f]", s, c.confidence, b.minX, 1 - b.maxY, b.width, b.height))
    }
    print(String(format: "{\"fp_prev\":%.4f,\"fg\":%d,\"fg_area\":%.4f,\"inst\":[%@],\"text\":[%@]}",
                 dp, cnt, total, inst.joined(separator: ","), texts.joined(separator: ",")))
}
