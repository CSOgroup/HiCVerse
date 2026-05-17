import {
  Component,
  ElementRef,
  Input,
  OnChanges,
  ViewChild,
} from '@angular/core';
import * as d3 from 'd3';

type ProfilePoint = {
  relative_bin: number;
  median_KR_OE: number;
  n_samples: number;
  n_contacts: number;
  target_start: number;
  target_end: number;
};

type ProfileSeries = {
  label: string;
  data: ProfilePoint[];
};

@Component({
  selector: 'app-promoter-profile-chart',
  standalone: true,
  templateUrl: './promoter-profile-chart.html',
  styleUrl: './promoter-profile-chart.css'
})
export class PromoterProfileChartComponent implements OnChanges {
    @Input() profiles: any[] = [];
    @Input() geneName: string = 'the gene';

  @ViewChild('chart', { static: true })
  chart!: ElementRef<HTMLDivElement>;

  ngOnChanges(): void {
    this.draw();
  }

  private draw(): void {
    if (!this.chart) return;

    const el = this.chart.nativeElement;
    el.innerHTML = '';

    if (!this.profiles?.length) return;

    const profileSeries: ProfileSeries[] = this.profiles
      .map((profile, index) => ({
        label: profile.label ?? `Profile ${index + 1}`,
        data: (profile.result?.data ?? [])
          .filter((d: any) => d.median_KR_OE !== null && d.relative_bin !== null)
          .map((d: any) => ({
            relative_bin: Number(d.relative_bin),
            median_KR_OE: Number(d.median_KR_OE),
            n_samples: Number(d.n_samples),
            n_contacts: Number(d.n_contacts),
            target_start: Number(d.target_start),
            target_end: Number(d.target_end),
          }))
          .sort((a: ProfilePoint, b: ProfilePoint) => a.relative_bin - b.relative_bin),
      }))
      .filter(profile => profile.data.length > 0);

    if (!profileSeries.length) return;

    const allPoints = profileSeries.flatMap(profile => profile.data);

    const width = el.clientWidth || 900;
    const height = 420;
    const margin = { top: 35, right: 35, bottom: 60, left: 75 };

    const svg = d3.select(el)
      .append('svg')
      .attr('width', width)
      .attr('height', height);

    const x = d3.scaleLinear()
      .domain(d3.extent(allPoints, d => d.relative_bin) as [number, number])
      .nice()
      .range([margin.left, width - margin.right]);

    const y = d3.scaleLinear()
      .domain([0, d3.max(allPoints, d => d.median_KR_OE) ?? 1])
      .nice()
      .range([height - margin.bottom, margin.top]);

    const color = d3.scaleOrdinal<string>()
      .domain(profileSeries.map((_, i) => String(i)))
      .range(d3.schemeTableau10);

    const line = d3.line<ProfilePoint>()
      .x(d => x(d.relative_bin))
      .y(d => y(d.median_KR_OE));

    svg.append('g')
      .attr('transform', `translate(0,${height - margin.bottom})`)
      .call(d3.axisBottom(x));

    svg.append('g')
      .attr('transform', `translate(${margin.left},0)`)
      .call(d3.axisLeft(y));

    svg.append('text')
      .attr('x', width / 2)
      .attr('y', height - 14)
      .attr('text-anchor', 'middle')
      .attr('fill', 'currentColor')
      .text('Distance from the promoter bin [ in 10kbp bins ]');

    svg.append('text')
      .attr('transform', 'rotate(-90)')
      .attr('x', -height / 2)
      .attr('y', 22)
      .attr('text-anchor', 'middle')
      .attr('fill', 'currentColor')
      .text('Median KR_OE');

    svg.append('line')
      .attr('x1', x(0))
      .attr('x2', x(0))
      .attr('y1', margin.top)
      .attr('y2', height - margin.bottom)
      .attr('stroke', '#999')
      .attr('stroke-dasharray', '4 4');

    svg.append('text')
      .attr('x', x(0) + 6)
      .attr('y', margin.top + 14)
      .attr('fill', 'currentColor')
      .text(this.geneName || 'the gene');

    const tooltip = d3.select(el)
      .append('div')
      .attr('class', 'tooltip')
      .style('display', 'none');

    profileSeries.forEach((profile, index) => {
      const stroke = color(String(index));

      svg.append('path')
        .datum(profile.data)
        .attr('fill', 'none')
        .attr('stroke', stroke)
        .attr('stroke-width', 2.25)
        .attr('d', line);

      svg.selectAll(`circle.profile-${index}`)
        .data(profile.data)
        .join('circle')
        .attr('class', `profile-${index}`)
        .attr('cx', d => x(d.relative_bin))
        .attr('cy', d => y(d.median_KR_OE))
        .attr('r', 4)
        .attr('fill', stroke)
        .on('mouseenter', (event, d) => {
          tooltip
            .style('display', 'block')
            .html(`
              <strong>${profile.label}</strong><br>
              relative bin: ${d.relative_bin}<br>
              median KR_OE: ${d.median_KR_OE.toFixed(3)}<br>
              samples: ${d.n_samples}<br>
              contacts: ${d.n_contacts}<br>
              ${d.target_start}-${d.target_end}
            `);
        })
        .on('mousemove', event => {
          tooltip
            .style('left', `${event.offsetX + 12}px`)
            .style('top', `${event.offsetY + 12}px`);
        })
        .on('mouseleave', () => {
          tooltip.style('display', 'none');
        });
    });

    const legend = svg.append('g')
      .attr('transform', `translate(${margin.left}, ${margin.top})`);

    profileSeries.forEach((profile, index) => {
      const row = legend.append('g')
        .attr('transform', `translate(0, ${index * 22})`);

      row.append('line')
        .attr('x1', 0)
        .attr('x2', 24)
        .attr('y1', 0)
        .attr('y2', 0)
        .attr('stroke', color(String(index)))
        .attr('stroke-width', 3);

      row.append('text')
        .attr('x', 32)
        .attr('y', 4)
        .attr('fill', 'currentColor')
        .attr('font-size', 12)
        .text(profile.label);
    });
  }
}
// import {
//   Component,
//   ElementRef,
//   Input,
//   OnChanges,
//   ViewChild,
// } from '@angular/core';
// import * as d3 from 'd3';

// @Component({
//   selector: 'app-promoter-profile-chart',
//   standalone: true,
//   templateUrl: './promoter-profile-chart.html',
//   styleUrl: './promoter-profile-chart.css'
// })
// export class PromoterProfileChartComponent implements OnChanges {
//   @Input() profiles: any[] = [];
//   @ViewChild('chart', { static: true }) chart!: ElementRef<HTMLDivElement>;

//   ngOnChanges(): void {
//     this.draw();
//   }

//   private draw(): void {
//     if (!this.chart || !this.data?.length) return;

//     const data = this.data
//       .filter(d => d.median_KR_OE !== null && d.relative_bin !== null)
//       .map(d => ({
//         relative_bin: Number(d.relative_bin),
//         median_KR_OE: Number(d.median_KR_OE),
//         n_samples: Number(d.n_samples),
//         n_contacts: Number(d.n_contacts),
//         target_start: Number(d.target_start),
//         target_end: Number(d.target_end),
//       }))
//       .sort((a, b) => a.relative_bin - b.relative_bin);

//     const el = this.chart.nativeElement;
//     el.innerHTML = '';

//     const width = el.clientWidth || 900;
//     const height = 420;
//     const margin = { top: 30, right: 30, bottom: 55, left: 70 };

//     const svg = d3.select(el)
//       .append('svg')
//       .attr('width', width)
//       .attr('height', height);

//     const x = d3.scaleLinear()
//       .domain(d3.extent(data, d => d.relative_bin) as [number, number])
//       .nice()
//       .range([margin.left, width - margin.right]);

//     const y = d3.scaleLinear()
//       .domain([0, d3.max(data, d => d.median_KR_OE) ?? 1])
//       .nice()
//       .range([height - margin.bottom, margin.top]);

//     const line = d3.line<any>()
//       .x(d => x(d.relative_bin))
//       .y(d => y(d.median_KR_OE));

//     svg.append('g')
//       .attr('transform', `translate(0,${height - margin.bottom})`)
//       .call(d3.axisBottom(x));

//     svg.append('g')
//       .attr('transform', `translate(${margin.left},0)`)
//       .call(d3.axisLeft(y));

//     svg.append('text')
//       .attr('x', width / 2)
//       .attr('y', height - 12)
//       .attr('text-anchor', 'middle')
//       .text('Relative bin from promoter');

//     svg.append('text')
//       .attr('transform', 'rotate(-90)')
//       .attr('x', -height / 2)
//       .attr('y', 20)
//       .attr('text-anchor', 'middle')
//       .text('Median KR_OE');

//     svg.append('line')
//       .attr('x1', x(0))
//       .attr('x2', x(0))
//       .attr('y1', margin.top)
//       .attr('y2', height - margin.bottom)
//       .attr('stroke', '#999')
//       .attr('stroke-dasharray', '4 4');

//     svg.append('text')
//       .attr('x', x(0) + 6)
//       .attr('y', margin.top + 12)
//       .text('promoter');

//     svg.append('path')
//       .datum(data)
//       .attr('fill', 'none')
//       .attr('stroke', 'currentColor')
//       .attr('stroke-width', 2)
//       .attr('d', line);

//     const tooltip = d3.select(el)
//       .append('div')
//       .attr('class', 'tooltip')
//       .style('display', 'none');

//     svg.selectAll('circle')
//       .data(data)
//       .join('circle')
//       .attr('cx', d => x(d.relative_bin))
//       .attr('cy', d => y(d.median_KR_OE))
//       .attr('r', 4)
//       .attr('fill', 'currentColor')
//       .on('mouseenter', (event, d) => {
//         tooltip
//           .style('display', 'block')
//           .html(`
//             <strong>Bin ${d.relative_bin}</strong><br>
//             median KR_OE: ${d.median_KR_OE.toFixed(3)}<br>
//             samples: ${d.n_samples}<br>
//             contacts: ${d.n_contacts}<br>
//             ${d.target_start}-${d.target_end}
//           `);
//       })
//       .on('mousemove', event => {
//         tooltip
//           .style('left', `${event.offsetX + 12}px`)
//           .style('top', `${event.offsetY + 12}px`);
//       })
//       .on('mouseleave', () => {
//         tooltip.style('display', 'none');
//       });
//   }
// }
