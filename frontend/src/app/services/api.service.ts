import { Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';

@Injectable({
  providedIn: 'root'
})
export class ApiService {

  private baseUrl = 'http://localhost:12000';

  constructor(private http: HttpClient) {}

  getRoot(): Observable<any> {
    return this.http.get(`${this.baseUrl}/`);
  }

  getData(): Observable<any> {
    return this.http.get(`${this.baseUrl}/your-endpoint`);
  }
}