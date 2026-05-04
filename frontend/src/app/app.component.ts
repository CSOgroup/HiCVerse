import { Component } from '@angular/core';
import { RouterOutlet } from '@angular/router';
import { environment } from '../environments/environment';

@Component({
  selector: 'app-root',
  standalone: true,              // 👈 REQUIRED
  imports: [RouterOutlet],       // 👈 REQUIRED
  templateUrl: './app.html',
  styleUrl: './app.css'
})
export class AppComponent {
  higlassUrl = environment.higlassUrl;
}
