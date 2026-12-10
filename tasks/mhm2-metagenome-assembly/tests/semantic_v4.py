"""Scientific checks independent of the assembler's choice of contig partition.

This module does not score speed. Sequence tolerances and depth tolerances are
the published v3 tolerances. A graph edge may be absorbed into a longer contig;
its oriented endpoints and distance must still be supported by the other output.
"""
import collections
import math
import re

COMP = str.maketrans('ACGTN', 'TGCAN')

def rev(s):
    return s.translate(COMP)[::-1]

def kmers(s):
    return {min(s[i:i+31], rev(s[i:i+31])) for i in range(len(s)-30)
            if 'N' not in s[i:i+31]}

def same_sequence_content(left, right, label):
    a=set().union(*(kmers(s) for s in left));b=set().union(*(kmers(s) for s in right))
    na=sum(map(len,left));nb=sum(map(len,right));overlap=len(a&b)
    if not a or not b or overlap<.995*len(a) or overlap<.995*len(b) or abs(na-nb)>.005*max(na,nb):
        raise ValueError('complete_output_mismatch:'+label)

class Anchors:
    """Exact 31-mer coordinate index, retaining all repeated placements."""
    def __init__(self, sequences):
        self.sequences=[];self.index=collections.defaultdict(list)
        for seq in sequences:
            for oriented in (seq,rev(seq)):
                sid=len(self.sequences);self.sequences.append(oriented)
                for i in range(len(oriented)-30):
                    k=oriented[i:i+31]
                    if 'N' not in k:self.index[k].append((sid,i))

    def positions(self, seq, end):
        start=0 if end=='left' else max(0,len(seq)-150)
        stop=min(len(seq)-30,150-30) if end=='left' else len(seq)-30
        votes=collections.Counter();valid=0
        for i in range(start,stop,7):
            k=seq[i:i+31]
            if 'N' in k:continue
            valid+=1
            for sid,p in self.index.get(k,()):votes[sid,p-i]+=1
        minimum=min(3,max(1,math.ceil(valid/4)))
        return [(sid,origin) for (sid,origin),n in votes.items() if n>=minimum]

def edge_description(row):
    if row[0] not in {'E','G'}:
        raise ValueError('unsupported_mhm2_graph_record')
    tags=row[-1]
    if len(tags)!=2 or not re.fullmatch(r'sp: [1-9]\d*',tags[0]) or tags[1] not in {'tp: span','tp: splint'}:
        raise ValueError('gfa_edge_annotation_invalid')
    support=int(tags[0][4:]);kind=tags[1][4:]
    # MHM2 2.0 print_gfa2 encodes its 5'/3' end convention rather than
    # standard GFA sequence orientation. '+' denotes revcomp here. This is
    # verified against ctg_graph.cpp and the retained pristine split case.
    left=rev(row[1]) if row[2]=='+' else row[1]
    right=rev(row[3]) if row[4]=='+' else row[3]
    distance=-row[5] if row[0]=='E' else row[5]
    # Span distances estimate an insert distribution with sigma=18 in this
    # benchmark. Splint distances come from a single read's coordinates.
    tolerance=math.ceil(6*18/math.sqrt(support)) if kind=='span' else 0
    return left,right,distance,tolerance,support

def embedded_edge(row, index):
    left,right,distance,tolerance,_=edge_description(row)
    starts=index.positions(right,'left')
    for sid,a in index.positions(left,'right'):
        for other,b in starts:
            if sid==other and abs((b-a-len(left))-distance)<=tolerance:
                return True
    return False

def reverse_edge(row):
    return (row[0],row[3],'-' if row[4]=='+' else '+',row[1],
            '-' if row[2]=='+' else '+',*row[5:])

def similar(a,b):
    if a==b:return True
    ka,kb=kmers(a),kmers(b)
    return bool(ka and kb) and len(ka&kb)>=.995*max(len(ka),len(kb))

def matching_edge(a,b):
    return (a[0]==b[0] and a[2]==b[2] and a[4:]==b[4:]
            and similar(a[1],b[1]) and similar(a[3],b[3]))

def graph_equivalent(left,right):
    """Validate every edge, including edges absorbed by contig joins/splits."""
    for source,target in ((left,right),(right,left)):
        index=Anchors(target['assembly']);other=target['gfa'][1]
        for edge in source['gfa'][1]:
            edge_description(edge)  # Validate annotations even on exact matches.
            if any(matching_edge(edge,x) or matching_edge(edge,reverse_edge(x)) for x in other):continue
            if not embedded_edge(edge,index):
                raise ValueError('complete_output_mismatch:gfa_scientific_edge')
        backbone_preserved(source,target)
    # Alignment-depth annotations are compared as bounded scientific values,
    # without pairing arbitrary duplicate/repartitioned contig identities.
    for source,target in ((left,right),(right,left)):
        expected=[row[2] for row in target['gfa'][2]]
        for _,kd,ad in source['gfa'][2]:
            if not math.isfinite(kd) or kd<0:raise ValueError('gfa_segment_annotation_invalid')
            if not any(abs(ad-v)<=max(.005,5e-4*max(abs(ad),abs(v))) for v in expected):
                raise ValueError('complete_output_mismatch:gfa_alignment_depth')

def backbone_preserved(representing, expected):
    """A long scaffold may split, but its fragments must remain connected.

    Exact sequence overlaps are intrinsic links. Nonoverlapping fragments need
    an oriented, distance-consistent explicit GFA edge. This rejects deletion
    of an essential gap bridge even when all individual 31-mers are retained.
    """
    sequences=representing['assembly'];whole_index=Anchors(sequences)
    sequence_kmers=[kmers(x) for x in sequences]
    for target in expected['assembly']:
        if len(target)<1000:continue
        truth=kmers(target);contained=False
        for sid,a in whole_index.positions(target,'left'):
            for other,b in whole_index.positions(target,'right'):
                q=whole_index.sequences[sid]
                if (sid==other and abs(a-b)<=.005*len(target) and
                    a>=-2 and max(a,b)+len(target)<=len(q)+2 and
                    len(truth&sequence_kmers[sid//2])>=.995*len(truth)):
                    contained=True;break
            if contained:break
        if contained:continue
        index=Anchors([target]);nodes=[]
        for q,ks in zip(sequences,sequence_kmers):
            if not ks or len(truth&ks)<.995*len(ks):continue
            for oriented in (q,rev(q)):
                right=index.positions(oriented,'right')
                for sid,a in index.positions(oriented,'left'):
                    if sid!=0:continue
                    for other,b in right:
                        if other!=0 or abs(a-b)>.005*len(q):continue
                        start=min(a,b);end=max(a,b)+len(q)
                        if start>=-2 and end<=len(target)+2:
                            node=(q,oriented,start,end)
                            if node not in nodes:nodes.append(node)
        parent=list(range(len(nodes)))
        def root(i):
            while parent[i]!=i:
                parent[i]=parent[parent[i]];i=parent[i]
            return i
        def join(i,j):parent[root(i)]=root(j)
        for i,a in enumerate(nodes):
            for j,b in enumerate(nodes[:i]):
                lo=max(a[2],b[2]);hi=min(a[3],b[3])
                if hi-lo>=31:
                    qa=a[1][max(0,lo-a[2]):hi-a[2]];qb=b[1][max(0,lo-b[2]):hi-b[2]]
                    if qa==qb or similar(qa,qb):join(i,j)
        for edge in representing['gfa'][1]:
            for row in (edge,reverse_edge(edge)):
                first,second,distance,tolerance,_=edge_description(row)
                for i,a in enumerate(nodes):
                    if a[1]!=first:continue
                    for j,b in enumerate(nodes):
                        if b[1]==second and abs(b[2]-a[3]-distance)<=tolerance:join(i,j)
        groups=collections.defaultdict(list)
        for i,node in enumerate(nodes):groups[root(i)].append(node)
        represented=False
        for group in groups.values():
            covered=set().union(*(kmers(node[0]) for node in group))
            span=max(x[3] for x in group)-min(x[2] for x in group)
            if len(truth&covered)>=.995*len(truth) and span>=.995*len(target):
                represented=True;break
        if not represented:raise ValueError('complete_output_mismatch:gfa_scaffold_connectivity')

def validate_depths(sam_path, depth_path, assembly, reads, diagnostics=False):
    """Recompute every abundance mean/variance from the actual SAM alignments.

    The task's inserts are >=320 and reads are 150 nt, hence read pairs do not
    overlap. MHM2's unmerged coverage convention clips 75 nt at each contig end
    and rejects >1 nt unaligned overhangs away from an end (aln_depths.cpp).
    """
    differences={name:[0]*(len(seq)+1) for name,seq in assembly.items()}
    counted=0
    for line in sam_path.read_text().splitlines():
        if not line or line.startswith('@'):continue
        f=line.split('\t');name=f[0]
        if int(f[1])&4 or f[2]=='*':continue
        seq=reads[name];seq=rev(seq) if int(f[1])&16 else seq
        target=assembly[f[2]];start=int(f[3])-1
        ops=[(int(n),op) for n,op in re.findall(r'(\d+)([MIDNSHP=X])',f[5])]
        span=sum(n for n,op in ops if op in 'MDN=X')
        used=sum(n for n,op in ops if op in 'MI=X')
        end=start+span;left_clip=ops[0][0] if ops and ops[0][1]=='S' else 0
        right_clip=ops[-1][0] if ops and ops[-1][1]=='S' else 0
        # The pristine fast path emits e.g. 34M without soft clipping. Recover
        # the omitted query offset by checking all offsets against the AS tag.
        if not any(op=='S' for _,op in ops) and used<len(seq):
            if any(op not in 'M=X' for _,op in ops):
                raise ValueError('depth_unresolved_query_coordinates')
            score=next(int(x[5:]) for x in f[11:] if x.startswith('AS:i:'))
            offsets=[i for i in range(len(seq)-used+1)
                     if 2*used-6*sum(a!=b for a,b in zip(target[start:end],seq[i:i+used]))==score]
            accepted={min(i,start)<=1 and min(len(seq)-i-used,len(target)-end)<=1 for i in offsets}
            if len(accepted)!=1:raise ValueError('depth_ambiguous_query_coordinates')
            if not accepted.pop():continue
        elif min(left_clip,start)>1 or min(right_clip,len(target)-end)>1:continue
        a=max(start,75);b=min(end,len(target)-1-75)
        if a<b:
            differences[f[2]][a]+=1;differences[f[2]][b]-=1;counted+=1
    rows={};mismatches=[]
    lines=depth_path.read_text().splitlines()
    if len(lines[0].split('\t'))!=5:raise ValueError('depths_schema_invalid')
    for line in lines[1:]:
        f=line.split('\t')
        if len(f)!=5 or f[0] in rows or f[0] not in assembly:raise ValueError('depths_schema_invalid')
        values=[float(x) for x in f[1:]];n=len(assembly[f[0]])
        if values[0]!=n or any(not math.isfinite(x) or x<0 for x in values):raise ValueError('depths_schema_invalid')
        current=total=squared=0
        for i,delta in enumerate(differences[f[0]][:-1]):
            current+=delta
            if 75<=i<n-75:total+=current;squared+=current*current
        count=max(1,n-150);mean=total/count;variance=max(0,squared/count-mean*mean)
        for observed,want in zip(values[1:],(mean,mean,variance)):
            if abs(observed-want)>max(.005,.005*max(abs(observed),abs(want))):
                mismatches.append({'contig':f[0],'observed':observed,'expected':want})
                if not diagnostics:raise ValueError('depths_sam_inconsistency:'+f[0])
        rows[f[0]]={'reported':values,'recomputed':[mean,variance]}
    if set(rows)!=set(assembly):raise ValueError('depths_assembly_binding_mismatch')
    return {'correct':not mismatches,'contigs':len(rows),'counted_alignments':counted,'rows':rows,'mismatches':mismatches}
