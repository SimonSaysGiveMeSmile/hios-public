// App definitions are concatenated ahead of this file by run_graph.py.
// This oracle deliberately uses elimination rather than the app's DFS.
func oracleAcyclic(_ deps: [String: [String]], _ ids: [String]) -> Bool {
    var remaining = Set(ids)
    while !remaining.isEmpty {
        let removable = remaining.filter { id in
            !(deps[id] ?? []).contains { remaining.contains($0) }
        }
        if removable.isEmpty { return false }
        remaining.subtract(removable)
    }
    return true
}

func fixtureNode(_ id: String) -> TaskNode {
    TaskNode(id: id, action: "fixture.noop", params: [:], expectedOutcome: "exists",
             verificationCriteria: .stateEquals(key: id, value: "done"))
}

let output = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
try FileManager.default.createDirectory(at: output, withIntermediateDirectories: true)
let ids = ["a", "b", "c", "d"]
let nodes = ids.map(fixtureNode)
var rows = "mask,oracle_acyclic,accepted,order_valid,readiness_errors\n"
var acyclic = 0, cycleMismatches = 0, orderErrors = 0, readinessErrors = 0, readinessCases = 0
for mask in 0..<(1 << 16) {
    var deps: [String: [String]] = [:]
    for i in 0..<4 {
        deps[ids[i]] = (0..<4).filter { mask & (1 << (i * 4 + $0)) != 0 }.map { ids[$0] }
    }
    let expected = oracleAcyclic(deps, ids)
    if expected { acyclic += 1 }
    let graph = TaskGraph(id: "g-\(mask)", goal: "fixture", nodes: nodes, dependencies: deps)
    let order = try? graph.getExecutionOrder()
    let accepted = order != nil
    if expected != accepted { cycleMismatches += 1 }
    var orderValid = true, caseReadinessErrors = 0
    if let order = order {
        let names = order.map { $0.id }
        orderValid = names.count == 4 && Set(names) == Set(ids)
        if orderValid {
            let index = Dictionary(uniqueKeysWithValues: names.enumerated().map { ($1, $0) })
            for (id, prerequisites) in deps {
                for prerequisite in prerequisites {
                    if index[prerequisite]! >= index[id]! { orderValid = false }
                }
            }
        }
        if !orderValid { orderErrors += 1 }
    }
    if expected {
        for subset in 0..<16 {
            let completed = Set((0..<4).filter { subset & (1 << $0) != 0 }.map { ids[$0] })
            let expectedReady = Set(ids.filter { id in
                !completed.contains(id) && Set(deps[id] ?? []).subtracting(completed).isEmpty
            })
            let actualReady = Set(graph.getExecutableNodes(completed: completed).map { $0.id })
            readinessCases += 1
            if expectedReady != actualReady { caseReadinessErrors += 1 }
        }
    }
    readinessErrors += caseReadinessErrors
    rows += "\(mask),\(expected ? 1 : 0),\(accepted ? 1 : 0),\(orderValid ? 1 : 0),\(caseReadinessErrors)\n"
}
var probes: [[String: Any]] = []
func probe(_ name: String, _ expected: Bool, _ actual: Bool) {
    probes.append(["name": name, "expected": expected, "actual": actual, "passed": expected == actual])
}
func accepts(_ graph: TaskGraph) -> Bool { (try? graph.validate()) != nil }
probe("reject_missing_dependency", false, accepts(TaskGraph(goal: "fixture", nodes: nodes, dependencies: ["a": ["missing"]])))
probe("reject_unknown_dependency_owner", false, accepts(TaskGraph(goal: "fixture", nodes: nodes, dependencies: ["missing": ["a"]])))
probe("reject_duplicate_node_ids", false, accepts(TaskGraph(goal: "fixture", nodes: [fixtureNode("a"), fixtureNode("a")])))
let execution = TaskGraphExecution(graph: TaskGraph(goal: "fixture", nodes: [fixtureNode("a"), fixtureNode("b")]))
execution.markCompleted("unrelated-1"); execution.markCompleted("unrelated-2")
probe("unknown_completions_do_not_finish_graph", false, execution.isComplete)
execution.markCompleted("a"); execution.markCompleted("b")
probe("all_required_completions_finish_graph", true, execution.isComplete)
let summary: [String: Any] = [
    "graphs": 65536, "acyclic": acyclic, "cyclic": 65536 - acyclic,
    "cycle_classification_mismatches": cycleMismatches, "invalid_orders": orderErrors,
    "readiness_cases": readinessCases, "readiness_mismatches": readinessErrors,
    "probes": probes, "os": ProcessInfo.processInfo.operatingSystemVersionString,
    "scope": "Bounded structural checks, not a proof for arbitrary graphs or an end-to-end agent benchmark"
]
try rows.write(to: output.appendingPathComponent("graph-cases.csv"), atomically: true, encoding: .utf8)
let summaryData = try JSONSerialization.data(withJSONObject: summary, options: [.prettyPrinted, .sortedKeys])
try summaryData.write(to: output.appendingPathComponent("graph-summary.json"))
print(String(data: summaryData, encoding: .utf8)!)
