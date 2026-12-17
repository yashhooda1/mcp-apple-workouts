//  CloudKitPlanStore.swift — HoodaRun
//
//  Reads workouts saved from the yashhooda.ai builder (CloudKit JS) out of the
//  signed-in user's PRIVATE CloudKit database, and marks each one with the
//  revision HoodaRun scheduled so the website can show "On Watch".
//
//  Record type `PlannedWorkout` (create it in CloudKit Console, or let the
//  first save in the Development environment create it, then deploy the
//  schema to Production):
//
//      date          String   YYYY-MM-DD   — Queryable + Sortable index
//      time          String   HH:MM or ""
//      name          String
//      sport         String   running | strength
//      workoutJSON   String   hooda.workouts.custom/v1 (same as the MCP feed)
//      rev           String   content hash; changes when the workout changes
//      source        String   web | mcp
//      scheduledRev  String   written here: the rev now on the Watch
//      syncedAt      Date/Time  written here
//
//  Also add a Queryable index on `recordName` (CloudKit requires it for
//  queries). Signing & Capabilities: iCloud › CloudKit, container below.

import CloudKit
import Foundation

enum CloudKitPlanStore {
    static let containerID = "iCloud.ai.yashhooda.HoodaRun"
    static let recordType = "PlannedWorkout"
    private static let enabledKey = "mcp.cloudkit.enabled"

    static var database: CKDatabase {
        CKContainer(identifier: containerID).privateCloudDatabase
    }

    /// Requires the iCloud › CloudKit entitlement (paid Apple Developer team).
    /// If the entitlement is ever removed, set this back to false — touching
    /// CKContainer without it crashes.
    static let available = true

    /// On by default; a toggle in settings can turn it off.
    static var isEnabled: Bool {
        get { available && (UserDefaults.standard.object(forKey: enabledKey) as? Bool ?? true) }
        set { UserDefaults.standard.set(newValue, forKey: enabledKey) }
    }

    static func accountAvailable() async -> Bool {
        guard available else { return false }
        return (try? await CKContainer(identifier: containerID).accountStatus()) == .available
    }

    /// Upcoming workouts (date >= `day`), with the CKRecord kept for write-back.
    /// `date` is a String (YYYY-MM-DD): CloudKit sorts Strings but rejects range
    /// predicates on them ("cannot be queried using filter type
    /// GREATER_THAN_OR_EQUALS"), so fetch all (needs `recordName` Queryable) and
    /// drop past days below. Text order is date order for this format.
    static func upcoming(from day: String) async throws -> [(item: MCPFeedWorkout, record: CKRecord)] {
        try await fetchUpcoming(from: day).pairs
    }

    /// As `upcoming`, plus the names of upcoming records that couldn't be read,
    /// so the sync can say so instead of dropping them without a word.
    static func fetchUpcoming(from day: String) async throws
        -> (pairs: [(item: MCPFeedWorkout, record: CKRecord)], skipped: [String]) {
        let query = CKQuery(recordType: recordType,
                            predicate: NSPredicate(value: true))
        query.sortDescriptors = [NSSortDescriptor(key: "date", ascending: true)]

        var records: [CKRecord] = []
        var (page, cursor) = try await database.records(matching: query, resultsLimit: 200)
        while true {
            for (_, result) in page {
                if case .success(let rec) = result { records.append(rec) }
            }
            guard let next = cursor else { break }
            (page, cursor) = try await database.records(continuingMatchFrom: next, resultsLimit: 200)
        }

        let decoder = JSONDecoder()
        var skipped: [String] = []
        let pairs: [(item: MCPFeedWorkout, record: CKRecord)] = records.compactMap { rec in
            guard let date = rec["date"] as? String, date >= day else { return nil }
            guard let rev = rec["rev"] as? String,
                  let name = rec["name"] as? String,
                  let json = (rec["workoutJSON"] as? String)?.data(using: .utf8),
                  let workout = try? decoder.decode(MCPCustomWorkout.self, from: json)
            else {   // malformed records are skipped, never scheduled, but reported
                skipped.append("\(rec["name"] as? String ?? "A workout") on \(date)")
                return nil
            }
            let time = (rec["time"] as? String).flatMap { $0.isEmpty ? nil : $0 }
            let item = MCPFeedWorkout(id: rec.recordID.recordName.uppercased(), rev: rev,
                                      date: date, time: time, name: name,
                                      sport: rec["sport"] as? String ?? "running",
                                      plan: nil, description: nil, workout: workout)
            return (item, rec)
        }
        return (pairs, skipped)
    }

    /// Write `scheduledRev` back only where it changed. Best-effort.
    static func markScheduled(_ pairs: [(item: MCPFeedWorkout, record: CKRecord)],
                              owned: [String: String]) async {
        let now = Date()
        let changed: [CKRecord] = pairs.compactMap { pair in
            let onWatch = owned[pair.item.id] == pair.item.rev ? pair.item.rev : ""
            guard (pair.record["scheduledRev"] as? String ?? "") != onWatch else { return nil }
            pair.record["scheduledRev"] = onWatch
            pair.record["syncedAt"] = now
            return pair.record
        }
        guard !changed.isEmpty else { return }
        _ = try? await database.modifyRecords(saving: changed, deleting: [],
                                              savePolicy: .changedKeys)
    }
}
