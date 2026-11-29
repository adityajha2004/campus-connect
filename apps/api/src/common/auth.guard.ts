import {
  CanActivate,
  ExecutionContext,
  ForbiddenException,
  Injectable,
  UnauthorizedException,
} from '@nestjs/common';
import * as jwt from 'jsonwebtoken';

export interface AuthUser {
  id: string;
  email: string;
  role: 'STUDENT' | 'ADMIN';
  collegeId: string;
  verificationStatus: string;
}

@Injectable()
export class AuthGuard implements CanActivate {
  canActivate(context: ExecutionContext): boolean {
    const req = context.switchToHttp().getRequest();
    const header: string | undefined = req.headers?.authorization;
    if (!header || !header.startsWith('Bearer ')) {
      throw new UnauthorizedException('Missing or invalid Authorization header');
    }
    const token = header.slice(7);
    try {
      const secret = process.env.SUPABASE_JWT_SECRET || process.env.JWT_SECRET || '';
      const payload = jwt.verify(token, secret) as Record<string, unknown>;
      req.user = {
        id: String(payload.sub),
        email: String(payload.email || ''),
        role: (payload.role as 'STUDENT' | 'ADMIN') || 'STUDENT',
        collegeId: String(payload.college_id || ''),
        verificationStatus: String(payload.verification_status || 'UNVERIFIED'),
      } satisfies AuthUser;
      return true;
    } catch {
      throw new UnauthorizedException('Invalid or expired authentication token');
    }
  }
}

@Injectable()
export class AdminGuard implements CanActivate {
  canActivate(context: ExecutionContext): boolean {
    const req = context.switchToHttp().getRequest();
    if (!req.user || req.user.role !== 'ADMIN') {
      throw new ForbiddenException('Administrator privileges required');
    }
    return true;
  }
}
