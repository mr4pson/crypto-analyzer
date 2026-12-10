import { Injectable } from '@nestjs/common';

export interface Health {
  status: 'ok';
  tradingMode: string;
  time: string;
}

@Injectable()
export class AppService {
  getData(): { message: string } {
    return { message: 'Crypto Analyzer API' };
  }

  getHealth(): Health {
    return {
      status: 'ok',
      tradingMode: process.env['TRADING_MODE'] ?? 'paper',
      time: new Date().toISOString(),
    };
  }
}
