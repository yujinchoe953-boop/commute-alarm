// 경로 지도 (Leaflet + OpenStreetMap 지도) · 노선 색은 수도권 전철 공식 색
const LINE_COLOR = {
  '1001': '#0052A4', '1002': '#00A84D', '1003': '#EF7C1C', '1004': '#00A5DE', '1005': '#996CAC',
  '1006': '#CD7C2F', '1007': '#747F00', '1008': '#E6186C', '1009': '#BDB092', '1075': '#F5A200',
  '1077': '#D4003B', '1063': '#77C4A3', '1065': '#0090D2', '1067': '#0C8E72', '1081': '#003DA5',
  '1092': '#B0CE18', '1093': '#8FC31F', '1094': '#6789CA', '1032': '#9A6292',
};
function lineColor(leg) {
  if (leg.line_id && LINE_COLOR[leg.line_id]) return LINE_COLOR[leg.line_id];
  const n = (leg.name || leg.line_name || '');
  if (n.includes('에버라인')) return '#56AD2D';
  if (n.includes('의정부')) return '#FDA600';
  if (n.includes('김포')) return '#A17800';
  if (n.includes('인천')) return '#7CA8D5';
  return '#8A94A6';
}
const hasGeo = route => (route.legs || []).some(l => (l.geo || []).length > 1);

function drawRouteMap(el, route, old) {
  if (old) old.remove();
  const map = L.map(el, {scrollWheelZoom: false, zoomControl: true});
  // 키가 필요 없는 OpenStreetMap 기본 지도 (흐리게 해서 노선이 잘 보이게)
  L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    attribution: '&copy; OpenStreetMap contributors', maxZoom: 18, className: 'map-tiles',
  }).addTo(map);
  const all = [];
  route.legs.forEach((leg, i) => {
    const pts = (leg.geo || []).map(p => [p[0], p[1]]);
    if (pts.length < 2) return;
    const color = lineColor(leg);
    L.polyline(pts, {color, weight: 6, opacity: .9}).addTo(map);
    leg.geo.forEach((p, j) => {
      const end = j === 0 || j === leg.geo.length - 1;
      L.circleMarker([p[0], p[1]], {radius: end ? 6 : 3.5, color, weight: end ? 3 : 2, fillColor: '#fff', fillOpacity: 1})
        .bindTooltip(esc(p[2]) + '역', {direction: 'top'}).addTo(map);
    });
    all.push(...pts);
  });
  // 승차 · 환승 · 하차 역 이름은 항상 보이게
  const legs = route.legs.filter(l => (l.geo || []).length > 1);
  legs.forEach((leg, i) => {
    const s = leg.geo[0];
    L.tooltip({permanent: true, direction: 'right', className: 'map-label'}).setLatLng([s[0], s[1]])
      .setContent((i === 0 ? '출발 ' : '환승 ') + esc(s[2])).addTo(map);
  });
  if (legs.length) {
    const e = legs[legs.length - 1].geo.slice(-1)[0];
    L.tooltip({permanent: true, direction: 'right', className: 'map-label'}).setLatLng([e[0], e[1]])
      .setContent('도착 ' + esc(e[2])).addTo(map);
  }
  if (all.length) map.fitBounds(all, {paddingTopLeft: [24, 24], paddingBottomRight: [96, 24]});  // 오른쪽은 역 이름표 자리
  return map;
}

const LINE_NAME = {'1001': '1호선', '1002': '2호선', '1003': '3호선', '1004': '4호선', '1005': '5호선', '1006': '6호선',
  '1007': '7호선', '1008': '8호선', '1009': '9호선', '1075': '수인분당선', '1077': '신분당선', '1063': '경의중앙선',
  '1065': '공항철도', '1067': '경춘선', '1081': '경강선', '1092': '우이신설선', '1093': '서해선', '1094': '신림선', '1032': 'GTX-A'};
const legLineName = leg => leg.line_name || (leg.type === 'subway' ? LINE_NAME[leg.line_id] : leg.name) || '';
// 노선 칩: ● 1호선
const lineChip = leg => `<span class="line-chip"><i style="background:${lineColor(leg)}"></i>${esc(legLineName(leg))}</span>`;
