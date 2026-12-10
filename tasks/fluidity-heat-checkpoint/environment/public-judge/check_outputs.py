"""Semantic validators for Fluidity stat, detector and appended VTK outputs."""
from pathlib import Path
import math, re, stat, struct, xml.etree.ElementTree as ET, zlib

MAX_FILES=96;MAX_TOTAL=64*1024**2;MAX_FILE=16*1024**2
_TYPES={'Float64':('d',8),'Float32':('f',4),'Int64':('q',8),'UInt64':('Q',8),'Int32':('i',4),'UInt32':('I',4),'Int16':('h',2),'UInt16':('H',2),'Int8':('b',1),'UInt8':('B',1)}


def tree(root):
    if not stat.S_ISDIR(root.lstat().st_mode):raise ValueError('output_root_directory_rejected')
    names=[];total=0
    for path in sorted(root.rglob('*')):
        info=path.lstat();relative=path.relative_to(root).as_posix()
        if stat.S_ISDIR(info.st_mode):continue
        if not stat.S_ISREG(info.st_mode) or info.st_size>MAX_FILE:raise ValueError('output_member_rejected')
        names.append(relative);total+=info.st_size
        if len(names)>MAX_FILES or total>MAX_TOTAL:raise ValueError('output_limits_exceeded')
    return names


def _read(path,limit=MAX_FILE):
    fd=__import__('os').open(path,__import__('os').O_RDONLY|__import__('os').O_NOFOLLOW)
    with __import__('os').fdopen(fd,'rb') as stream:
        info=__import__('os').fstat(stream.fileno());data=stream.read(limit+1)
    if not stat.S_ISREG(info.st_mode) or len(data)!=info.st_size or len(data)>limit:raise ValueError('output_file_rejected')
    return data


def stat_values(path):
    data=_read(path).decode('ascii')
    if 'value="fluidity/4.1.16"' not in data:raise ValueError('fluidity_version_mismatch')
    fields=[]
    for match in re.finditer(r'<field\s+([^>]*)/>',data):
        attributes=dict(re.findall(r'(\w+)="([^"]*)"',match.group(1)))
        if not {'column','name','statistic'}<=attributes.keys():raise ValueError('stat_header_rejected')
        fields.append((int(attributes['column']),attributes['name'],attributes['statistic'],int(attributes.get('components','1'))))
    if not fields or len({x[0] for x in fields})!=len(fields):raise ValueError('stat_header_rejected')
    fmt=re.search(r'<constant name="format" type="string" value="([^"]+)"',data)
    if not fmt:raise ValueError('stat_format_missing')
    if fmt.group(1)=='plain_text':
        rows=[]
        for line in data.split('</header>',1)[1].splitlines():
            if not line.strip():continue
            row=tuple(float(x) for x in line.split())
            if any(not math.isfinite(x) for x in row):raise ValueError('stat_nonfinite')
            rows.append(row)
    elif fmt.group(1)=='binary':
        raw=_read(path.with_suffix(path.suffix+'.dat'))
        width=max(c+n-1 for c,_,_,n in fields)
        if len(raw)%8 or len(raw)//8%width:raise ValueError('detector_binary_shape')
        values=struct.unpack('<'+'d'*(len(raw)//8),raw);rows=[tuple(values[i:i+width]) for i in range(0,len(values),width)]
        if any(not math.isfinite(x) for row in rows for x in row):raise ValueError('stat_nonfinite')
    else:raise ValueError('stat_format_rejected')
    if not rows:raise ValueError('stat_rows_missing')
    # ElapsedWallTime is scheduling noise; every other complete series remains associated by field.
    keep=[]
    for column,name,kind,n in fields:
        if name=='ElapsedWallTime':continue
        for component in range(n):keep.append((name,kind,component,tuple(row[column-1+component] for row in rows)))
    return tuple(keep)


def _vtk(path):
    data=_read(path);start=data.find(b'<AppendedData encoding="raw">');close=data.rfind(b'</AppendedData>')
    if start<0 or close<0:raise ValueError('vtk_appended_data_required')
    mark=data.find(b'_',start,close)
    if mark<0:raise ValueError('vtk_appended_marker')
    xml=data[:mark+1]+b'\n'+data[close:]
    try:root=ET.fromstring(xml)
    except ET.ParseError as error:raise ValueError('vtk_xml_rejected') from error
    if root.tag!='VTKFile' or root.attrib.get('type')!='UnstructuredGrid':raise ValueError('vtk_schema_rejected')
    header_type=root.attrib.get('header_type','UInt32')
    if header_type not in ('UInt32','UInt64'):raise ValueError('vtk_schema_rejected')
    byte_order=root.attrib.get('byte_order')
    if byte_order not in ('LittleEndian','BigEndian'):raise ValueError('vtk_byte_order_rejected')
    endian='<' if byte_order=='LittleEndian' else '>'
    hcode,hwidth=('I',4) if header_type=='UInt32' else ('Q',8)
    compressor=root.attrib.get('compressor')
    if compressor not in (None,'','vtkZLibDataCompressor'):raise ValueError('vtk_compressor_rejected')
    piece=root.find('./UnstructuredGrid/Piece')
    if piece is None:raise ValueError('vtk_piece_missing')
    shape=(int(piece.attrib['NumberOfPoints']),int(piece.attrib['NumberOfCells']))
    blob=data[mark+1:close];arrays=[];seen=set()
    parents={child:parent.tag for parent in piece.iter() for child in parent}
    for node in piece.iter('DataArray'):
        name=node.attrib.get('Name');typ=node.attrib.get('type');form=node.attrib.get('format');off=node.attrib.get('offset')
        key=(parents.get(node,''),name)
        if not name or typ not in _TYPES or form!='appended' or off is None or key in seen:raise ValueError('vtk_array_contract')
        seen.add(key);offset=int(off)
        if not 0<=offset<=len(blob)-hwidth:raise ValueError('vtk_offset_bounds')
        if not compressor:
            # SetCompressor(NULL) is a valid VTK representation. Its header is
            # one byte count, not a zlib block table; compare decoded arrays.
            size=struct.unpack_from(endian+hcode,blob,offset)[0]
            cursor=offset+hwidth
            if size>MAX_FILE or cursor+size>len(blob):raise ValueError('vtk_uncompressed_bounds')
            raw=blob[cursor:cursor+size]
        else:
            if offset+3*hwidth>len(blob):raise ValueError('vtk_block_header_bounds')
            nblocks,block,last=struct.unpack_from(endian+3*hcode,blob,offset)
            if not 1<=nblocks<=4096 or not 0<block<=MAX_FILE or not 0<last<=block:raise ValueError('vtk_block_header')
            expected=(nblocks-1)*block+last
            if expected>MAX_FILE:raise ValueError('vtk_uncompressed_limit')
            header=hwidth*(3+nblocks)
            if offset+header>len(blob):raise ValueError('vtk_block_header_bounds')
            sizes=struct.unpack_from(endian+hcode*nblocks,blob,offset+3*hwidth);cursor=offset+header;raw=bytearray()
            for index,size in enumerate(sizes):
                if not 0<size<=MAX_FILE or cursor+size>len(blob):raise ValueError('vtk_compressed_bounds')
                target=last if index==nblocks-1 else block
                try:
                    decoder=zlib.decompressobj();part=decoder.decompress(blob[cursor:cursor+size],target+1)
                except zlib.error as error:raise ValueError('vtk_compressed_invalid') from error
                if len(part)!=target or not decoder.eof or decoder.unconsumed_tail or decoder.unused_data:raise ValueError('vtk_compressed_shape')
                raw.extend(part);cursor+=size
            if len(raw)!=expected:raise ValueError('vtk_uncompressed_size')
        code,width=_TYPES[typ]
        if len(raw)%width:raise ValueError('vtk_array_alignment')
        values=struct.unpack(endian+code*(len(raw)//width),raw)
        if code in 'df' and any(not math.isfinite(x) for x in values):raise ValueError('vtk_nonfinite')
        arrays.append((key,typ,int(node.attrib.get('NumberOfComponents','1')),values))
    if not arrays:raise ValueError('vtk_arrays_missing')
    return shape,tuple(arrays)


def read(root,kind):
    names=tree(root)
    if kind=='heat':
        required={'heat.stat','heat_0.pvtu','heat_1.pvtu','heat_0/heat_0_0.vtu','heat_0/heat_0_1.vtu','heat_1/heat_1_0.vtu','heat_1/heat_1_1.vtu','heat_flredecomp.flml'}
        stats={'heat.stat':stat_values(root/'heat.stat')}
    else:
        required={'lagrangian_detectors_1_checkpoint.flml','lagrangian_detectors_CoordinateMesh_1_checkpoint.msh','lagrangian_detectors_checkpoint.detectors','lagrangian_detectors_checkpoint.detectors.dat','lagrangian_detectors_checkpoint.stat','lagrangian_detectors_checkpoint_0.vtu','lagrangian_detectors_checkpoint_1.vtu'}
        stats={name:stat_values(root/name) for name in ('lagrangian_detectors_checkpoint.detectors','lagrangian_detectors_checkpoint.stat')}
    if not required.issubset(names):raise ValueError('workflow_output_inventory_missing')
    vtk={name:_vtk(root/name) for name in names if name.endswith('.vtu')}
    raw={name:_read(root/name) for name in names if name.endswith(('.msh','.halo','.groups','.positions.dat'))}
    return {'names':tuple(names),'stats':stats,'vtk':vtk,'raw':raw}


def _close(a,b):
    if type(a)!=type(b):raise ValueError('workflow_output_type')
    if isinstance(a,dict):
        if set(a)!=set(b):raise ValueError('workflow_output_schema')
        for key in a:_close(a[key],b[key])
    elif isinstance(a,(tuple,list)):
        if len(a)!=len(b):raise ValueError('workflow_output_length')
        for left,right in zip(a,b):_close(left,right)
    elif isinstance(a,float):
        if not math.isclose(a,b,rel_tol=2e-9,abs_tol=2e-10):raise ValueError('workflow_numeric_mismatch')
    elif a!=b:raise ValueError('workflow_output_mismatch')


def equivalent(actual,expected):_close(actual,expected)


def restart_equivalent(actual,expected):
    def view(value):
        return {
            'stats':value['stats'],
            'vtk':{name:data for name,data in value['vtk'].items() if name.startswith('lagrangian_detectors_checkpoint_')},
            'raw':{name:data for name,data in value['raw'].items() if 'checkpoint' in name},
        }
    _close(view(actual),view(expected))


def scientific(root,recipe):
    """Retain the official absolute tests in addition to baseline equivalence."""
    if recipe['kind']=='heat':
        fields={(name,kind,component):series for name,kind,component,series in stat_values(root/'heat.stat')}
        integral=fields[('Tracer','integral',0)][-1]
        error=fields[('ScalarAbsoluteDifference','max',0)][-1]
        if recipe['finish']==200.0 and (abs(integral-1.0)>=1e-3 or abs(error-9.9e-5)>=5e-9):
            raise ValueError('official_heat_science_gate')
        return {'tracer_integral':integral,'scalar_absolute_difference_max':error,
                'official_full_time_gate_passed':recipe['finish']==200.0}
    fields={(name,kind,component):series for name,kind,component,series in stat_values(root/'lagrangian_detectors_checkpoint.detectors')}
    expected=[]
    for name in ('Xvals.txt','Yvals.txt'):
        expected.append(tuple(float(x) for x in _read(root/name).decode('ascii').split()))
    if len(expected[0])!=100 or len(expected[1])!=100:raise ValueError('detector_reference_shape')
    maximum=0.0
    for index in range(100):
        name=f'Steve_{index+1:03d}'
        maximum=max(maximum,abs(fields[(name,'position',0)][-1]-expected[0][index]),
                    abs(fields[(name,'position',1)][-1]-expected[1][index]))
    if maximum>=1e-6:raise ValueError('official_checkpoint_trajectory_gate')
    return {'detectors':100,'max_endpoint_error':maximum,'official_trajectory_gate_passed':True}
