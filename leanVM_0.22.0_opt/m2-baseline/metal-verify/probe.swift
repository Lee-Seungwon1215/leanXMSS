import Foundation
import Metal
guard let d = MTLCreateSystemDefaultDevice() else {fatalError("No Metal device")}
print("device",d.name)
print("dispatch",d.supportsCounterSampling(.atDispatchBoundary))
print("stage",d.supportsCounterSampling(.atStageBoundary))
print("counterSets",d.counterSets?.map{$0.name} ?? [])
print("unified",d.hasUnifiedMemory,"workingSetBytes",d.recommendedMaxWorkingSetSize)
if CommandLine.arguments.count>1 {
    let source=try String(contentsOfFile: CommandLine.arguments[1],encoding:.utf8)
    let a=ProcessInfo.processInfo.systemUptime
    let library=try d.makeLibrary(source:source,options:nil)
    print("library seconds",ProcessInfo.processInfo.systemUptime-a)
    for name in library.functionNames.sorted() {
        let t=ProcessInfo.processInfo.systemUptime
        let p=try d.makeComputePipelineState(function:library.makeFunction(name:name)!)
        print(name,p.threadExecutionWidth,p.maxTotalThreadsPerThreadgroup,ProcessInfo.processInfo.systemUptime-t)
    }
}
