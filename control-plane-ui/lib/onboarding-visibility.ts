import {
  getAISystems,
  getAgentVersions,
  getAgents,
  getRaiRulesUnified,
  getRuntimeIdentities,
} from "@/lib/api";

export async function hasCompleteOnboardingInventory(): Promise<boolean> {
  const [systems, runtimes, rules] = await Promise.all([
    getAISystems(),
    getRuntimeIdentities(),
    getRaiRulesUnified({ limit: 1 }),
  ]);
  if (!systems.data.length || !runtimes.data.length || rules.data.total === 0) return false;

  // One agent with a version is enough: stop there instead of loading every agent of every
  // system and every version of every agent.
  for (const system of systems.data) {
    const agents = await getAgents(system.id);
    for (const agent of agents.data) {
      const versions = await getAgentVersions(agent.id);
      if (versions.data.length > 0) return true;
    }
  }
  return false;
}
