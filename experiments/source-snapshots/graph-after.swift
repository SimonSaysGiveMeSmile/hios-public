import Combine
//
//  Tool.swift
//  HiOS
//
//  Universal tool protocol for HiOS automation
//

import Foundation

/// Tool parameter definition
struct ToolParameter {
    let type: ParameterType
    let description: String
    let required: Bool
    let defaultValue: Any?

    enum ParameterType {
        case string
        case number
        case boolean
        case array
        case object
    }
}

/// Tool execution result
enum ToolResult {
    case success(data: [String: Any])
    case failure(error: ToolError)
    case needsConfirmation(action: String, context: [String: Any])
    case partialSuccess(completed: [String], failed: [String])
}

/// Tool error with recovery information
struct ToolError: Error {
    let code: String
    let message: String
    let recoverable: Bool
    let suggestedRetry: RetryStrategy?

    enum RetryStrategy {
        case immediate
        case withDelay(seconds: Double)
        case withAlternativeParams(params: [String: Any])
        case withAlternativeSelector(selector: String)
        case skipAndContinue
    }
}

/// Universal tool protocol
protocol Tool {
    /// Unique tool identifier
    var name: String { get }

    /// Human-readable description
    var description: String { get }

    /// Tool category for organization
    var category: ToolCategory { get }

    /// Input parameter schema
    var inputSchema: [String: ToolParameter] { get }

    /// Execute the tool with given parameters
    func execute(params: [String: Any]) async throws -> ToolResult

    /// Validate parameters before execution
    func validate(params: [String: Any]) -> Bool
}

/// Tool categories
enum ToolCategory: String {
    case browser = "Browser"
    case system = "System"
    case calendar = "Calendar"
    case reminders = "Reminders"
    case contacts = "Contacts"
    case photos = "Photos"
    case notes = "Notes"
    case files = "Files"
    case ocr = "OCR"
    case messaging = "Messaging"
    case automation = "Automation"
    case mail = "Mail"
    case maps = "Maps"
}

/// Default validation implementation
extension Tool {
    func validate(params: [String: Any]) -> Bool {
        // Check all required parameters are present
        for (key, param) in inputSchema where param.required {
            if params[key] == nil {
                return false
            }
        }
        return true
    }
}

//
//  TaskNode.swift
//  HiOS
//
//  HiOS task node representation
//

import Foundation

/// Verification criteria for task completion
enum VerificationCriteria: Codable {
    case pageContains(text: String)
    case elementExists(selector: String)
    case urlMatches(pattern: String)
    case stateEquals(key: String, value: String)
    case custom(description: String)  // For LLM-based verification

    enum CodingKeys: String, CodingKey {
        case type, text, selector, pattern, key, value, description
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        let type = try container.decode(String.self, forKey: .type)

        switch type {
        case "pageContains":
            let text = try container.decode(String.self, forKey: .text)
            self = .pageContains(text: text)
        case "elementExists":
            let selector = try container.decode(String.self, forKey: .selector)
            self = .elementExists(selector: selector)
        case "urlMatches":
            let pattern = try container.decode(String.self, forKey: .pattern)
            self = .urlMatches(pattern: pattern)
        case "stateEquals":
            let key = try container.decode(String.self, forKey: .key)
            let value = try container.decode(String.self, forKey: .value)
            self = .stateEquals(key: key, value: value)
        case "custom":
            let description = try container.decode(String.self, forKey: .description)
            self = .custom(description: description)
        default:
            throw DecodingError.dataCorruptedError(forKey: .type, in: container, debugDescription: "Unknown verification type")
        }
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)

        switch self {
        case .pageContains(let text):
            try container.encode("pageContains", forKey: .type)
            try container.encode(text, forKey: .text)
        case .elementExists(let selector):
            try container.encode("elementExists", forKey: .type)
            try container.encode(selector, forKey: .selector)
        case .urlMatches(let pattern):
            try container.encode("urlMatches", forKey: .type)
            try container.encode(pattern, forKey: .pattern)
        case .stateEquals(let key, let value):
            try container.encode("stateEquals", forKey: .type)
            try container.encode(key, forKey: .key)
            try container.encode(value, forKey: .value)
        case .custom(let description):
            try container.encode("custom", forKey: .type)
            try container.encode(description, forKey: .description)
        }
    }
}

/// Single task node in execution graph
struct TaskNode: Identifiable, Codable {
    let id: String
    let action: String  // Tool name
    let params: [String: AnyCodable]
    let expectedOutcome: String
    let verificationCriteria: VerificationCriteria
    let retryable: Bool
    let maxRetries: Int

    enum CodingKeys: String, CodingKey {
        case id, action, params, expectedOutcome, verificationCriteria, retryable, maxRetries
    }

    init(
        id: String = UUID().uuidString,
        action: String,
        params: [String: Any],
        expectedOutcome: String,
        verificationCriteria: VerificationCriteria,
        retryable: Bool = true,
        maxRetries: Int = 3
    ) {
        self.id = id
        self.action = action
        self.params = params.mapValues { AnyCodable($0) }
        self.expectedOutcome = expectedOutcome
        self.verificationCriteria = verificationCriteria
        self.retryable = retryable
        self.maxRetries = maxRetries
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = try container.decodeIfPresent(String.self, forKey: .id) ?? UUID().uuidString
        action = try container.decode(String.self, forKey: .action)
        params = try container.decode([String: AnyCodable].self, forKey: .params)
        expectedOutcome = try container.decode(String.self, forKey: .expectedOutcome)
        verificationCriteria = try container.decode(VerificationCriteria.self, forKey: .verificationCriteria)
        retryable = try container.decodeIfPresent(Bool.self, forKey: .retryable) ?? true
        maxRetries = try container.decodeIfPresent(Int.self, forKey: .maxRetries) ?? 3
    }
}

/// Type-erased codable wrapper for Any
struct AnyCodable: Codable {
    let value: Any

    init(_ value: Any) {
        self.value = value
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()

        if let string = try? container.decode(String.self) {
            value = string
        } else if let int = try? container.decode(Int.self) {
            value = int
        } else if let double = try? container.decode(Double.self) {
            value = double
        } else if let bool = try? container.decode(Bool.self) {
            value = bool
        } else if let array = try? container.decode([AnyCodable].self) {
            value = array.map { $0.value }
        } else if let dict = try? container.decode([String: AnyCodable].self) {
            value = dict.mapValues { $0.value }
        } else {
            value = NSNull()
        }
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()

        switch value {
        case let string as String:
            try container.encode(string)
        case let int as Int:
            try container.encode(int)
        case let double as Double:
            try container.encode(double)
        case let bool as Bool:
            try container.encode(bool)
        case let array as [Any]:
            try container.encode(array.map { AnyCodable($0) })
        case let dict as [String: Any]:
            try container.encode(dict.mapValues { AnyCodable($0) })
        default:
            try container.encodeNil()
        }
    }
}

//
//  TaskGraph.swift
//  HiOS
//
//  Multi-step task representation with dependency tracking
//

import Foundation

/// Task execution graph with dependencies
struct TaskGraph: Codable {
    let id: String
    let goal: String
    let nodes: [TaskNode]
    let dependencies: [String: [String]]  // node_id -> [dependency_ids]
    let createdAt: Date
    let estimatedDuration: TimeInterval?

    enum CodingKeys: String, CodingKey {
        case id, goal, nodes, dependencies, createdAt, estimatedDuration
    }

    init(
        id: String = UUID().uuidString,
        goal: String,
        nodes: [TaskNode],
        dependencies: [String: [String]] = [:],
        estimatedDuration: TimeInterval? = nil
    ) {
        self.id = id
        self.goal = goal
        self.nodes = nodes
        self.dependencies = dependencies
        self.createdAt = Date()
        self.estimatedDuration = estimatedDuration
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = try container.decodeIfPresent(String.self, forKey: .id) ?? UUID().uuidString
        goal = try container.decode(String.self, forKey: .goal)
        nodes = try container.decode([TaskNode].self, forKey: .nodes)
        dependencies = try container.decodeIfPresent([String: [String]].self, forKey: .dependencies) ?? [:]
        createdAt = try container.decodeIfPresent(Date.self, forKey: .createdAt) ?? Date()
        estimatedDuration = try container.decodeIfPresent(TimeInterval.self, forKey: .estimatedDuration)
    }

    /// Get nodes that can be executed in parallel (no dependencies or dependencies met)
    func getExecutableNodes(completed: Set<String>) -> [TaskNode] {
        nodes.filter { node in
            // Node not yet completed
            guard !completed.contains(node.id) else { return false }

            // Check if all dependencies are met
            let deps = dependencies[node.id] ?? []
            return deps.allSatisfy { completed.contains($0) }
        }
    }

    /// Get nodes that depend on a given node
    func getDependentNodes(of nodeId: String) -> [TaskNode] {
        let dependentIds = dependencies
            .filter { $0.value.contains(nodeId) }
            .map { $0.key }

        return nodes.filter { dependentIds.contains($0.id) }
    }

    /// Validate graph structure (no cycles, all dependencies exist)
    func validate() throws {
        // Check all dependency IDs exist
        var nodeIds = Set<String>()
        for node in nodes {
            guard nodeIds.insert(node.id).inserted else {
                throw TaskGraphError.duplicateNode(node.id)
            }
        }
        for (nodeId, deps) in dependencies {
            guard nodeIds.contains(nodeId) else {
                throw TaskGraphError.invalidNode(nodeId)
            }
            for depId in deps {
                guard nodeIds.contains(depId) else {
                    throw TaskGraphError.missingDependency(depId)
                }
            }
        }

        // Check for cycles using DFS
        var visited = Set<String>()
        var recursionStack = Set<String>()

        func hasCycle(_ nodeId: String) -> Bool {
            visited.insert(nodeId)
            recursionStack.insert(nodeId)

            for depId in dependencies[nodeId] ?? [] {
                if !visited.contains(depId) {
                    if hasCycle(depId) {
                        return true
                    }
                } else if recursionStack.contains(depId) {
                    return true
                }
            }

            recursionStack.remove(nodeId)
            return false
        }

        for node in nodes {
            if !visited.contains(node.id) {
                if hasCycle(node.id) {
                    throw TaskGraphError.cyclicDependency
                }
            }
        }
    }

    /// Get execution order (topological sort)
    func getExecutionOrder() throws -> [TaskNode] {
        try validate()

        var result: [TaskNode] = []
        var visited = Set<String>()

        func visit(_ nodeId: String) {
            guard !visited.contains(nodeId) else { return }
            visited.insert(nodeId)

            // Visit dependencies first
            for depId in dependencies[nodeId] ?? [] {
                visit(depId)
            }

            // Add current node
            if let node = nodes.first(where: { $0.id == nodeId }) {
                result.append(node)
            }
        }

        for node in nodes {
            visit(node.id)
        }

        return result
    }
}

/// Task graph errors
enum TaskGraphError: Error, LocalizedError {
    case duplicateNode(String)
    case invalidNode(String)
    case missingDependency(String)
    case cyclicDependency

    var errorDescription: String? {
        switch self {
        case .duplicateNode(let id):
            return "Duplicate node ID: \(id)"
        case .invalidNode(let id):
            return "Invalid node ID: \(id)"
        case .missingDependency(let id):
            return "Missing dependency: \(id)"
        case .cyclicDependency:
            return "Cyclic dependency detected in task graph"
        }
    }
}

/// Task execution state tracking
class TaskGraphExecution: ObservableObject {
    let graph: TaskGraph
    @Published var completedNodes: Set<String> = []
    @Published var failedNodes: Set<String> = []
    @Published var currentNode: TaskNode?
    @Published var startTime: Date?
    @Published var endTime: Date?
    @Published var nodeExecutions: [String: NodeExecution] = [:]

    init(graph: TaskGraph) {
        self.graph = graph
    }

    var isComplete: Bool {
        graph.nodes.allSatisfy { completedNodes.contains($0.id) }
    }

    var hasFailed: Bool {
        !failedNodes.isEmpty
    }

    var progress: Double {
        guard !graph.nodes.isEmpty else { return 0 }
        return Double(completedNodes.count) / Double(graph.nodes.count)
    }

    var duration: TimeInterval? {
        guard let start = startTime else { return nil }
        let end = endTime ?? Date()
        return end.timeIntervalSince(start)
    }

    func markCompleted(_ nodeId: String) {
        guard graph.nodes.contains(where: { $0.id == nodeId }) else { return }
        completedNodes.insert(nodeId)
        failedNodes.remove(nodeId)
    }

    func markFailed(_ nodeId: String) {
        failedNodes.insert(nodeId)
    }

    func start() {
        startTime = Date()
    }

    func finish() {
        endTime = Date()
    }

    func storeResult(_ nodeId: String, result: ToolResult) {
        nodeExecutions[nodeId] = NodeExecution(nodeId: nodeId, result: result, timestamp: Date())
    }
}

struct NodeExecution {
    let nodeId: String
    let result: ToolResult
    let timestamp: Date
}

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
