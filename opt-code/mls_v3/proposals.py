"""Coverage-first proposals; negative or unavailable proxy gain is never a veto."""
from collections import Counter, defaultdict
import itertools
import math
from pathlib import Path

from legacy import (Planner, Timing, identity, read_segments, read_spef,
                    routed_cuts, signature, utility, v1)


def partition_key(p):
    return identity(dict(net=p["net"], sinks=sorted(p["sink_pins"])))[:16]


def criticality(timing):
    """Count each (logical net, endpoint) once, across competing paths."""
    per_net, per_sink = defaultdict(dict), defaultdict(dict)
    for path in timing.paths.values():
        endpoint = path["endpoint"]
        mass = max(0, -timing.endpoints[endpoint])
        for net, driver, sink, delay in path["branches"]:
            weight = mass*(1+max(0, delay))
            per_net[net][endpoint] = max(per_net[net].get(endpoint, 0), weight)
            per_sink[net, sink][endpoint] = max(per_sink[net, sink].get(endpoint, 0), weight)
    return ({n:sum(e.values()) for n,e in per_net.items()},
            {k:sum(e.values()) for k,e in per_sink.items()})


class LayerModel:
    def __init__(self, planner):
        self.layers, self.groups = planner.layers, defaultdict(list)
        for segments in planner.segments.values():
            for a,b in segments:
                if a[2] != b[2]:
                    continue
                length = v1.l1(a[:2], b[:2])/planner.d.dbu
                if not length:
                    continue
                die = int(self.layers[a[2]]["level"] > 10)
                direction = "H" if a[1] == b[1] else "V"
                bucket = 0 if length < 50 else 1 if length < 200 else 2
                self.groups[die, direction, bucket].append((a[2], length))
                self.groups[die, direction, -1].append((a[2], length))
        self.coefficients={key:tuple(sum(self.layers[layer][k]*w for layer,w in rows)/sum(w for _,w in rows)
                                     for k in ('r','c')) for key,rows in self.groups.items()}

    def rc(self, die, direction, length):
        bucket = 0 if length < 50 else 1 if length < 200 else 2
        key=(die,direction,bucket)
        if len(self.groups[key]) < 10:
            key=(die,direction,-1)
        if not self.groups[key]:
            raise ValueError("No empirical layer observations for direction")
        return self.coefficients[key]

    def summary(self):
        return {f"{d}:{direction}:{bucket}": dict(samples=len(rows),
                length_um=sum(w for _,w in rows), layers=dict(Counter(l for l,_ in rows)))
                for (d,direction,bucket),rows in self.groups.items()}


class Proposer(Planner):
    def __init__(self, directory, config, drt=None):
        super().__init__(directory, config["base"])
        self.options = config
        self.drt = Timing(drt) if drt else None
        self.critical, self.sink_critical = criticality(self.drt or self.timing)
        self.layer_model = LayerModel(self) if config["profile"] != "coverage" else None
        if self.drt:
            self.timing = self.drt
        self.net_diagnostics = {}

    def access_resistance(self, levels, target):
        if self.layer_model and target==11:
            if not hasattr(self,'_upper_access_r'):
                weights=Counter()
                for direction in ('H','V'):
                    for layer,w in self.layer_model.groups[1,direction,-1]:weights[layer]+=w
                self._upper_access_r=(sum(super(Proposer,self).access_resistance({self.layers[layer]['level']},target)*w
                                        for layer,w in weights.items())/sum(weights.values()) if weights else None)
            if self._upper_access_r is not None:return self._upper_access_r
        return super().access_resistance(levels,target)

    def wire_rc(self, a,b,die,old):
        r,c,length,edges = super().wire_rc(a,b,die,old)
        if self.layer_model:
            step = self.resources.grids[die][2]/self.d.dbu
            r,c = 0,0
            for direction in ("H","V"):
                part = sum(e[3] == direction for e in edges)*step
                if part:
                    rr,cc = self.layer_model.rc(die,direction,part)
                    r += rr*part
                    c += cc*part
            access = max(0,length-len(edges)*step)
            coeffs = [self.layer_model.rc(die,d, max(access,1)) for d in ("H","V")]
            r += access*max(v[0] for v in coeffs)
            c += access*max(v[1] for v in coeffs)
        return r,c,length,edges

    def candidates_for(self, net, rc):
        points = [p.xy for p in net.pins]
        names = [p.inst+":"+p.port for p in net.pins]
        highfan = len(points)-1 > self.cfg["max_fanout"]
        cuts, reasons = [], []
        if not highfan:
            tree = v1.rmst(points)
            cuts += [v1.cut_partition(len(points),tree,e,net.driver) for e in tree]
        if self.options["profile"] != "coverage" and rc:
            try:
                cuts += routed_cuts(net,rc)
            except ValueError as e:
                reasons.append(str(e))
        cuts = {tuple(t):(s,t) for s,t in cuts if net.driver in s and t
                and (not highfan or len(t) <= self.options["branch_sinks"])}
        if not cuts:
            self.net_diagnostics[net.name] = dict(candidates=0, reasons=reasons or ["no_partition"])
            return []
        def rank(part):
            s,t = part
            critical = sum(self.sink_critical.get((net.name,names[i]),0) for i in t)
            span = sum(max(points[i][axis] for i in t)-min(points[i][axis] for i in t) for axis in (0,1))
            separation = min(v1.l1(points[i],points[j]) for i in s for j in t)
            return (-critical,-(span+separation),tuple(t))
        old = self.resources.routed_edges(self.segments.get(net.name,[]))
        self.cache = {}
        old_delays = None
        if rc and not highfan:
            try:
                old_delays = rc.delays(names[net.driver],{n:self.pins[n]["cap"] for i,n in enumerate(names) if i != net.driver},self.pins[names[net.driver]]["resistance"])
            except (KeyError,ValueError) as e:
                reasons.append("proxy: "+str(e))
        proposals = []
        for source,sink in sorted(cuts.values(),key=rank)[:self.cfg["branches_per_net"]]:
            # Unlike v2 this distance is an anchor, never an eligibility test.
            i,j = min(itertools.product(source,sink),key=lambda ij:(v1.l1(points[ij[0]],points[ij[1]]),ij))
            aa = self.region_sites([points[k] for k in source],points[i])
            bb = self.region_sites([points[k] for k in sink],points[j])
            pairs = sorted(itertools.product(aa,bb),key=lambda ab:(
                sum(v1.l1(points[k],ab[0]) for k in source)+sum(v1.l1(points[k],ab[1]) for k in sink)+v1.l1(*ab),ab))
            for a,b in pairs[:self.cfg["candidate_pairs_per_branch"]]:
                if self.sites.conflict(a,b):
                    continue
                forecast_error = None
                proposal = None
                if old_delays is not None and not self.expired():
                    try:
                        proposal = self.predict_pair(net,source,sink,a,b,old,old_delays)
                    except (ValueError,KeyError) as e:
                        forecast_error = str(e)
                if proposal is None:
                    # Preserve the proposal when the cheap approximation is
                    # inapplicable (especially large source sides). Full GRT
                    # and official DRT remain the feasibility/value tests.
                    delta = dict(tns=0,wns=0,congestion=0,wirelength=0,hbt=-2,access=0)
                    proposal = dict(operation="insert",net=net.name,
                         sink_pins=[[net.pins[k].inst,net.pins[k].port] for k in sink],
                         sites=[list(a),list(b)],hbt_delta=2,predicted=delta,
                         utility=utility(delta,self.cfg),model="geometry_proposal_without_timing_claim",
                         proxy_unavailable=forecast_error or ("high_fanout_subtree" if highfan else "proxy_budget_or_RC"))
                proposal.update(criticality=self.critical.get(net.name,0),high_fanout=highfan,
                                migrated_sinks=len(sink),fanout=len(points)-1,
                                partition=partition_key(proposal))
                if self.layer_model and "predicted_top_edges" in proposal:
                    proposal["model"] += "; empirical_observed_layer_RC"
                proposal["id"] = signature(proposal)
                proposals.append(proposal)
        self.net_diagnostics[net.name] = dict(candidates=len(proposals),high_fanout=highfan,
                                             partitions=len(cuts),reasons=reasons)
        return proposals

    def run(self, required_nets=()):
        pool, exclusions = [], Counter()
        for net in self.d.nets:
            if not net.eligible or net.name in self.ndr or len(net.pins)<2 or net.name not in self.segments:
                exclusions["immutable_or_ineligible"] += 1
                continue
            highfan = len(net.pins)-1 > self.cfg["max_fanout"]
            if highfan and (self.options["profile"] == "coverage" or not self.drt or self.critical.get(net.name,0)<=0):
                exclusions["high_fanout_not_official_critical"] += 1
                continue
            span = sum(max(p.xy[i] for p in net.pins)-min(p.xy[i] for p in net.pins) for i in (0,1))/self.d.dbu
            old = self.resources.routed_edges(self.segments[net.name])
            pressure = sum(self.resources.potential(*self.resources.edges[e][:2]) for e in old)/max(1,len(old))
            pool.append(dict(net=net,span=span,geometry=(1+pressure)*span,
                             timing=self.critical.get(net.name,0)))
        queues = [sorted(pool,key=lambda p:(-p["timing"],-p["geometry"],p["net"].name)),
                  sorted(pool,key=lambda p:(-p["geometry"],p["net"].name)),
                  sorted(pool,key=lambda p:identity(p["net"].name))]
        # Interleave screening streams before any proxy work; replenish empty
        # nets until the productive-net target is reached.
        order,seen=[],set()
        for row in itertools.zip_longest(*queues):
            for item in row:
                if item and item["net"].name not in seen:
                    order.append(item["net"]);seen.add(item["net"].name)
        required=set(required_nets)
        order=sorted((n for n in order if n.name in required),key=lambda n:n.name)+[n for n in order if n.name not in required]
        wanted = {n.name for n in order}
        rc_nets = {n.name:n for n in read_spef(self.directory/"mls_bottom.spef") if n.name in wanted}
        proposals,productive=[],0
        limit=math.floor(self.sites.capacity*self.cfg["max_hbt_fraction"])
        if len(self.d.existing)+2<=limit:
            for net in order:
                found=self.candidates_for(net,rc_nets.get(net.name))
                if found:
                    productive+=1
                    proposals.extend(found)
                if productive>=self.options["target_nets"]:
                    break
        else:
            exclusions["hbt_capacity"]+=1
        proposals=list({p["id"]:p for p in proposals}.values())
        geometry={p["net"].name:p["geometry"] for p in pool}
        for p in proposals:
            p["geometry_priority"]=geometry[p["net"]]
        return dict(candidates=proposals,productive_nets=productive,eligible_nets=len(pool),
                    scanned_nets=len(self.net_diagnostics),net_diagnostics=self.net_diagnostics,
                    exclusions=dict(exclusions),coverage=self.timing.coverage(),
                    required_nets=sorted(required),missing_required_nets=sorted(required-set(self.net_diagnostics)),
                    layer_model=self.layer_model.summary() if self.layer_model else None,
                    empirical_RC=bool(self.layer_model),official_timing=bool(self.drt))


def queue_candidates(proposals, tried, net_counts, partition_counts, limit=6):
    eligible=[p for p in proposals if p["id"] not in tried]
    def fairness(p):
        return (net_counts.get(p["net"],0),partition_counts.get(p["partition"],0))
    streams=[sorted(eligible,key=lambda p:(*fairness(p),-p.get("criticality",0),-p.get("utility",0),p["id"])),
             sorted(eligible,key=lambda p:(*fairness(p),-p.get("geometry_priority",0),-p.get("utility",0),p["id"])),
             sorted(eligible,key=lambda p:(*fairness(p),identity(p["id"])))]
    selected,used,counts=[],set(),Counter()
    for source in (0,0,0,1,1,2):
        if len(selected)>=limit:break
        options=[p for p in streams[source] if p["id"] not in used and counts[p["net"]]<2]
        if options:
            # Reconsider counts after every pick: distinct nets first.
            p=min(options,key=lambda p:(counts[p["net"]],streams[source].index(p)))
            selected.append(dict(p,queue_source=("timing","geometry","explore")[source]));used.add(p["id"]);counts[p["net"]]+=1
    if len(selected)<limit:
        for p in streams[0]:
            if p["id"] not in used and counts[p["net"]]<2:
                selected.append(dict(p,queue_source="fill"));used.add(p["id"]);counts[p["net"]]+=1
            if len(selected)>=limit:break
    return selected


def site_refinements(operations, pitch):
    for index,old in enumerate(operations):
        for h in (0,1):
            for dx,dy in ((pitch,0),(-pitch,0),(0,pitch),(0,-pitch)):
                p=dict(old,sites=[list(xy) for xy in old["sites"]],edit="site",replace_net=old["net"])
                p["sites"][h][0]+=dx;p["sites"][h][1]+=dy
                p["id"]=signature(p);p["partition"]=partition_key(p)
                yield p
